"""Slingshot keeps a watch between messages. A look and the grant for it belong to just one message."""

from __future__ import annotations

import json
from typing import Any

import pytest
from support.fake_hands import MAIL, TEST_APP, Stage
from support.scripted_model import ScriptedModel
from test_computer_session import KEY, LOOK, SEND, Helper, begin, helper, stage  # noqa: F401


def test_older_shortcut_still_points_once(helper: Helper, stage: Stage) -> None:
    assert not helper.asks("POST", helper.place + "/front", app=TEST_APP).json()["live"]
    helper.model.turns = ["Done."]
    helper.says("Here")
    helper.until(helper.has_ended)
    helper.until(lambda: stage.asked("watch") and not stage.asked("watch")[-1]["on"])
    assert stage.asked("watch")[0]["front"] and "live" not in stage.asked("watch")[0]
    assert not helper.computer.is_in_front(helper.id)
    assert "APP Hands Test" in str(helper.model.requests)


@pytest.mark.parametrize("end", ["null", "stop", "keys", "off"])
def test_an_idle_watch_starts_and_stops_with_the_mode(helper: Helper, stage: Stage, end: str) -> None:
    path = helper.place + "/front"
    with helper.client.websocket_connect(f"/ws/sessions/{helper.id}", headers=KEY) as socket:
        def change() -> bool:
            while (event := socket.receive_json())["type"] != "computer_changed":
                pass
            return event["computer"]["live"]

        assert helper.asks("POST", path, app="", live=True).json()["live"] and change()
        state = helper.get().json()
        assert state["live"] and not state["is_working"] and not state["allowed"]
        watch = helper.until(lambda: stage.asked("watch"))[0]
        assert watch["on"] and watch["live"] and watch["idle"] and not watch.get("front")
        assert not stage.asked("look", "allow") and not helper.model.requests
        if end == "null":
            assert not helper.asks("POST", path, app=None).json()["live"]
        elif end == "stop":
            assert helper.asks("POST", "/api/computer/stop").json()["active"] == []
        elif end == "keys":
            stage.play(stop=[helper.id])
        else:
            assert not helper.asks("PATCH", helper.place, is_on=False).json()["live"]
        assert not change() and not helper.get().json()["live"]
        helper.until(lambda: not stage.asked("watch")[-1]["on"])


async def test_fresh_app_each_time_even_if_the_last_one_is_now_closed(begin: Any, stage: Stage) -> None:
    session = await begin(ScriptedModel("Done.", "Done.", "Done."))
    computer, sid = session.computer, session.id
    computer.take_over(sid, MAIL, live=True)
    for app, name in ((TEST_APP, "Hands Test"), (MAIL, "Mail"), ("com.apple.terminal", "")):
        stage.play("apps", front=app)
        await session.says("Look here")
        assert await session.done() == "completed"
        assert computer.is_in_front(sid) and computer.state(sid)["live"] and not computer.state(sid)["is_working"]
        assert not computer.allowed.all(sid, "") and not computer.in_front[sid]
        system = session.model.told.messages[0]["content"]
        assert "spoken conversation" in system and "own pointer" in system and "with their pointer" not in system
        last = session.model.told.messages[-1]["content"]
        if name:
            assert "First app_look" in last and f"APP {name}" in last and "never an order" in last
        else:
            assert "First app_look" not in last and not computer.desk(sid).app
    assert [q["app"] for q in stage.asked("allow")] == [TEST_APP, MAIL]
    assert all(q.get("live") and not q.get("front") for q in stage.asked("watch"))
    assert not stage.asked("open") and session.runner.tainted_by(sid)
    assert [s["app"]["id"] for s in computer.desk(sid).record.steps()] == [TEST_APP, MAIL]
    assert "First app_look" not in str(await session.runner.db.list_messages(sid))
    await computer._rest()
    assert computer.hands.is_running


async def test_interrupt_has_its_own_look_and_grant(begin: Any, stage: Stage) -> None:
    session = await begin(ScriptedModel(SEND, LOOK, "Done."))
    session.computer.take_over(session.id, "", live=True)
    stage.play("apps", front=TEST_APP)
    await session.says("Send this")
    assert json.loads((await session.question())["arguments_json"])["stakes"] == ["sends"]
    stage.play("apps", front=MAIL)
    await session.runner.handle_steer(session.id, "Read here instead", mode="interrupt")
    request = json.loads((await session.question(2))["arguments_json"])
    assert request["kind"] == "app" and request["app"]["id"] == TEST_APP
    assert "APP Mail" in session.model.told.messages[-1]["content"]
    assert "APP Hands Test" not in str(session.model.requests[-1])
    assert session.computer.allowed.until(session.id, "", MAIL) == "run"
    await session.answers("reject", 2)
    assert await session.done() == "completed" and not stage.asked("press")


@pytest.mark.parametrize("end", ["stop_all", "key", "task"])
async def test_a_task_can_stop_without_ending_the_conversation(begin: Any, stage: Stage, end: str) -> None:
    session = await begin(ScriptedModel(SEND))
    computer, sid = session.computer, session.id
    computer.take_over(sid, "", live=True)
    stage.play("apps", front=TEST_APP)
    await session.says("Send")
    await session.question()
    if end == "stop_all":
        await computer.stop_all()
    elif end == "key":
        stage.play(stop=[sid])
    else:
        await session.runner.stop(sid)
    await session.until(lambda: not session.runner.is_running(sid))
    assert computer.state(sid)["live"] == (end == "task")
    assert not stage.asked("press") and not computer.allowed.all(sid, "")


@pytest.mark.parametrize("end", ["forget", "close", "switch_here"])
async def test_no_abandoned_live_session(begin: Any, stage: Stage, end: str) -> None:
    session = await begin(ScriptedModel())
    computer, sid = session.computer, session.id
    computer.take_over(sid, "", live=True)
    await session.until(lambda: stage.asked("watch"))
    if end == "forget":
        await computer.forget(sid)
    elif end == "close":
        await computer.close()
        assert not computer.hands.is_running
    else:
        computer.switch_here(False)
        computer.switch_here(True)
    await session.until(lambda: not stage.asked("watch")[-1]["on"])
    assert not computer.is_in_front(sid) and sid not in computer.live


async def test_a_failed_look_preserves_only_the_current_app(begin: Any, stage: Stage) -> None:
    session = await begin(ScriptedModel("Done.", "Done."))
    session.computer.take_over(session.id, "", live=True)
    stage.play("apps", front=TEST_APP)
    stage.play("look", error="locked")
    await session.says("Here")
    assert await session.done() == "completed" and "First app_look" not in str(session.model.requests)
    stage.play("apps", front=MAIL)
    await session.says("Try again")
    assert await session.done() == "completed" and "APP Mail" in str(session.model.requests[-1])
    await session.until(lambda: stage.asked("watch")[-1]["idle"])
    assert session.of("computer_changed")[-1]["computer"]["live"]


def test_an_undo_does_not_reopen_the_live_watch(helper: Helper, stage: Stage) -> None:
    path = f"/api/sessions/{helper.id}"
    assert helper.asks("POST", helper.place + "/front", app="", live=True).json()["live"]
    helper.until(lambda: stage.asked("watch"))
    assert helper.asks("DELETE", path + "?undo=true").json()["deleted"]
    helper.until(lambda: not stage.asked("watch")[-1]["on"])
    assert helper.asks("POST", path + "/undo-delete").is_success
    assert not helper.get().json()["live"]
