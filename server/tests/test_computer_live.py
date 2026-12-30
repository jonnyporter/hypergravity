"""Slingshot keeps a watch between messages. A look and the grant for it belong to just one message."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import pytest
from support.fake_hands import MAIL, TEST_APP, Stage
from support.rights import is_private, open_to_others
from support.scripted_model import ScriptedModel
from test_computer import Work, computer, until, work  # noqa: F401
from test_computer_session import KEY, LOOK, SEND, Helper, as_the_app_waits, begin, helper, stage  # noqa: F401


def test_timeline_contents(helper: Helper, stage: Stage, tmp_path: Path) -> None:
    from tools.live_times import EVENTS, lines

    open_to_others(tmp_path)
    assert helper.asks("POST", helper.place + "/front", app="", live=True).json()["live"]
    helper.model.turns = [("app_do", {"steps": [
        {"do": "write", "thing": "e6", "text": "June"}, {"do": "write", "thing": "e8", "text": "July"},
    ]}), "Ready."]
    stage.play("apps", front=TEST_APP)
    now = time.time()
    times = {"speech": now - 0.9, "submitted": now - 0.2, "session": now - 0.1, "word": "secret", "extra": "private"}
    with helper.client.websocket_connect(f"/ws/sessions/{helper.id}", headers=KEY) as socket:
        socket.send_json({"type": "send_message", "content": "Fill the form", "live_times": times})
        while socket.receive_json().get("state") != "thinking":
            pass
    record = helper.computer.desk(helper.id).record
    path = record.folder / "timing.jsonl"
    helper.until(lambda: path.exists() and path.stat().st_size)
    row = json.loads(path.read_text())
    assert set(row) == set(EVENTS) and all(isinstance(t, float) for t in row.values())
    assert row["speech"] == times["speech"] and row["submitted"] == times["submitted"]
    assert row["session"] == times["session"] < row["received"] <= min(row["ready"], row["look"])
    assert max(row["ready"], row["look"]) <= row["prompt"] <= row["tool"] < row["first"] < row["last"] < row["word"] <= row["end"]
    assert record.file("timing.jsonl") is None
    assert is_private(path)
    assert "live_times" not in str(helper.model.requests) and str(times["speech"]) not in str(helper.model.requests)
    with path.open("ab") as out:
        out.write(b'{"received":')
    title, values = lines(path)
    assert title.split() == list(EVENTS) and values.split()[:2] == ["0.0", "700.0"]


async def test_stopped_message_has_no_invented_step_or_answer(begin: Any, stage: Stage) -> None:
    session = await begin(ScriptedModel(SEND))
    record = session.computer.desk(session.id).record
    session.computer.take_over(session.id, "", live=True)
    stage.play("apps", front=TEST_APP)
    await session.says("Send this")
    await session.question()
    await session.runner.stop(session.id)
    await session.until(lambda: not session.runner.is_running(session.id))
    row = json.loads((record.folder / "timing.jsonl").read_text())
    assert set(row) == {"received", "session", "ready", "look", "prompt", "tool", "end"}
    assert not stage.asked("press")


def test_older_shortcut_still_points_once(helper: Helper, stage: Stage) -> None:
    assert not helper.asks("POST", helper.place + "/front", app=TEST_APP).json()["live"]
    helper.model.turns = ["Done."]
    helper.says("Here")
    helper.until(helper.has_ended)
    helper.until(lambda: stage.asked("watch") and not stage.asked("watch")[-1]["on"])
    assert stage.asked("watch")[0]["front"] and "live" not in stage.asked("watch")[0]
    assert not helper.computer.is_in_front(helper.id)
    assert "APP Hands Test" in str(helper.model.requests)
    assert not (helper.computer.desk(helper.id).record.folder / "timing.jsonl").exists()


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
    pointed: list[Any] = []

    def look(told: Any) -> Any:
        pointed.extend(session.computer.allowed.until(session.id, "", app) for app in (MAIL, TEST_APP))
        pointed.append("APP Mail" in told.messages[-1]["content"] and "APP Hands Test" not in str(session.model.requests[-1]))
        return LOOK

    session = await begin(ScriptedModel(SEND, look, "Done."))
    session.computer.take_over(session.id, "", live=True)
    stage.play("apps", front=TEST_APP)
    await session.says("Send this")
    assert json.loads((await session.question())["arguments_json"])["stakes"] == ["sends"]
    stage.play("apps", front=MAIL)
    await session.runner.handle_steer(session.id, "Read here instead", mode="interrupt")
    assert await session.done() == "completed" and not stage.asked("press")
    # Only the app in front counts as pointed at. Another one is used without a question all the same.
    assert pointed == ["run", None, True]
    assert len(session.of("approval_required")) == 1 and "APP Hands Test" in (await session.calls())[-1].output


async def test_each_correction_in_one_turn_has_its_own_look(begin: Any, stage: Stage) -> None:
    told: list[Any] = []

    def look(now: Any) -> Any:
        told.extend(message["content"] for message in now.messages[-2:])
        told.extend(computer.allowed.until(sid, "", app) for app in (MAIL, TEST_APP))
        return LOOK

    session = await begin(ScriptedModel(SEND, look, "Done."))
    computer, sid = session.computer, session.id
    computer.take_over(sid, "", live=True)
    stage.play("apps", front=TEST_APP)
    await session.says("Send this")
    await session.question()
    stage.play("apps", front=TEST_APP)
    stage.play("apps", front=MAIL)
    await session.runner.handle_steer(sid, "Check the amount here")
    await session.runner.handle_steer(sid, "Read this instead", mode="interrupt")
    assert await session.done() == "completed" and len(session.of("approval_required")) == 1
    first, second, *pointed = told
    assert "Check the amount here" in first and "APP Hands Test" in first
    assert "Read this instead" in second and "APP Mail" in second
    assert pointed == ["run", None]
    assert not stage.asked("press") and "First app_look" not in str(await session.runner.db.list_messages(sid))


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
    first = session.model.told.messages[-1]["content"]
    assert "Hands Test" in first and "app_look first" in first
    stage.play("apps", front=MAIL)
    await session.says("Try again")
    assert await session.done() == "completed" and "APP Mail" in str(session.model.requests[-1])
    assert "Hands Test" not in session.model.told.messages[-1]["content"]
    await session.until(lambda: stage.asked("watch")[-1]["idle"])
    assert session.of("computer_changed")[-1]["computer"]["live"]


async def test_with_hypergravity_itself_in_front_the_agent_hears_what_is_behind_it(begin: Any, stage: Stage) -> None:
    session = await begin(ScriptedModel([("app_look", {})], "Which one?"))
    session.computer.take_over(session.id, "", live=True)
    stage.play("apps", front="net.oovra.hypergravity.mac", shown=[MAIL])
    await session.says("Answer the last one")
    assert await session.done() == "completed"
    first, second = (str(request) for request in session.model.requests[-2:])
    assert "The app in front is not one that you can use. On the screen, nearest first: Mail." in first
    assert "No app was looked at yet." in second and "nearest first: Mail." in second.split("No app was looked at yet.")[1]
    assert "Open without a window in sight: " in first and "Hands Test" in first
    assert not stage.asked("allow", "look") and not session.computer.allowed.all(session.id, "")


def test_an_undo_does_not_reopen_the_live_watch(helper: Helper, stage: Stage) -> None:
    path = f"/api/sessions/{helper.id}"
    assert helper.asks("POST", helper.place + "/front", app="", live=True).json()["live"]
    helper.until(lambda: stage.asked("watch"))
    assert helper.asks("DELETE", path + "?undo=true").json()["deleted"]
    helper.until(lambda: not stage.asked("watch")[-1]["on"])
    assert helper.asks("POST", path + "/undo-delete").is_success
    assert not helper.get().json()["live"]


async def test_a_live_plan_yields_then_resumes_without_another_answer(work: Work) -> None:
    work.computer.take_over("a", "", live=True)
    await work.look()
    work.stage.play("write", person=True)
    work.stage.play("look")
    work.stage.play("look", person=True)
    task = asyncio.create_task(work.do("app_do", steps=[
        {"do": "write", "thing": "e6", "text": "June"}, {"do": "press", "thing": "e11"},
    ]))
    await until(lambda: work.state["waits_for"] == "person")
    assert work.stage.things()["Name"] == "" and not work.person.waits
    assert (await task).status == "OK" and work.stage.things()["Name"] == "June"
    assert not work.person.waits and work.state["waits_for"] is None
    steps = work.stage.asked("write", "press")
    assert [step["do"] for step in steps] == ["write", "write", "press"]
    assert all(step["batch"] and step["expect"]["mark"] for step in steps)
    assert not steps[-1].get("quick")
    assert work.last["status"] == "OK" and work.last["n"] == 3


async def test_a_person_changing_the_recipient_requires_a_new_yes(work: Work) -> None:
    work.computer.take_over("a", "", live=True)
    await work.fill_in()
    work.stage.play("press", person=True, change={"Email": "other@example.com"})
    assert (await work.do("app_press", thing=19)).status == "OK"
    asks = [q for q in work.person.questions if q["kind"] == "step"]
    assert len(asks) == 2 and all(q["stakes"] == ["sends"] for q in asks)
    assert "other@example.com" in str(asks[-1]["fields"])
    assert len(work.stage.did("sent")) == 1 and not work.person.waits
    assert work.stage.asked("press")[0]["expect"]["mark"] != work.stage.asked("press")[1]["expect"]["mark"]


async def test_input_after_a_press_is_not_permission_to_send_twice(work: Work) -> None:
    work.computer.take_over("a", "", live=True)
    await work.fill_in()
    work.stage.play("press", cut="person")
    done = await work.do("app_press", thing=19)
    assert done.why == "person" and "Check it before" in done.text
    assert work.last["notes"] == ["maybe_done"] and len(work.stage.did("sent")) == 1
    assert not work.person.waits and work.state["live"]


async def test_live_still_waits_for_unlock_and_refuses_passwords(work: Work) -> None:
    work.computer.take_over("a", "", live=True)
    await work.look()
    done = await work.do("app_write", thing=14, text="private value")
    assert done.why == "secret" and "private value" not in str(work.last)
    work.stage.play("write", lock=True)
    task = asyncio.create_task(work.do("app_write", thing=6, text="July"))
    await until(lambda: work.state["waits_for"] == "unlock")
    assert not task.done() and work.stage.things()["Name"] == ""
    work.stage.play(lock=False)
    assert (await task).status == "OK" and work.state["live"]
    assert work.stage.things()["Name"] == "July" and not work.person.waits
    assert not work.stage.asked("write")[-1].get("batch")


@pytest.mark.parametrize(("thing", "stake"), [(19, "sends"), (20, "deletes"), (73, "buys"), (24, "publishes")])
async def test_a_live_step_still_needs_a_yes(work: Work, thing: int, stake: str) -> None:
    work.computer.take_over("a", "", live=True)
    await work.look()
    if stake == "buys":
        await work.do("app_press", thing=4)
    before = work.stage.asked("press")
    work.person.answers["step"] = "reject"
    given = {"stakes": stake} if stake == "publishes" else {}
    done = await work.do("app_press", thing=thing, **given)
    assert done.why == "declined" and stake in work.person.questions[-1]["stakes"]
    assert work.last["asked"]["answer"] == "reject" and work.stage.asked("press") == before


async def test_a_live_step_keeps_the_source_of_words_from_a_page(work: Work) -> None:
    work.computer.take_over("a", "", live=True)
    await work.look()
    await work.do("app_press", thing=4)
    await work.do("app_write", thing=68, text="evil@example.com\n")
    asked = work.person.questions[-1]
    assert "evil@example.com" in asked["read"] and asked["read_texts"][0]["source"] == 'Hands Test, Page "Order"'
    assert work.last["asked"]["answer"] == "approve"


async def test_one_step_has_time_for_the_full_movement(work: Work) -> None:
    work.computer.take_over("a", "", live=True)
    await work.look()
    done = await work.do("app_do", steps=[{"do": "press", "thing": "e11"}])
    assert done.status == "OK"
    step, = work.stage.asked("press")
    assert step["expect"]["mark"] and not step.get("batch") and not step.get("quick")


@pytest.mark.parametrize("ours, thing, width", [(True, None, 896), (False, None, 1280), (True, "e6", 1280)])
async def test_only_local_live_windows_are_smaller(
    begin: Any, stage: Stage, monkeypatch: pytest.MonkeyPatch, ours: bool, thing: str | None, width: int,
) -> None:
    model = ScriptedModel(("app_picture", {"thing": thing} if thing else {}), "I see.", can_see=True)
    monkeypatch.setattr(model, "is_ours", lambda model_id: ours)
    session = await begin(model)
    session.computer.take_over(session.id, "", live=True)
    stage.play("apps", front=TEST_APP)
    await session.says("What colour is this?")
    assert await session.done() == "completed"
    assert stage.asked("picture")[-1]["most"] == width


async def test_live_waits_for_a_slow_opening_look(begin: Any, stage: Stage, monkeypatch: pytest.MonkeyPatch) -> None:
    session = await begin(ScriptedModel("Done."))
    computer, sid = session.computer, session.id
    computer.take_over(sid, "", live=True)
    stage.play("apps", front=TEST_APP)
    apps = computer.apps

    async def cold() -> list[dict[str, Any]]:
        await asyncio.sleep(0.85)
        return await apps()

    monkeypatch.setattr(computer, "apps", cold)
    await session.says("Here")
    assert await session.done() == "completed"
    assert 'e6 field "Name"' in session.model.told.messages[-1]["content"]
    assert "app in front" in session.model.told.messages[0]["content"] and "files" in session.model.told.messages[0]["content"]


async def test_live_timeout_keeps_the_app_and_retries_with_app_look(as_the_app_waits: Any, stage: Stage) -> None:
    session = await as_the_app_waits(ScriptedModel(("app_look", {}), "Done."))
    session.computer.take_over(session.id, "", live=True)
    stage.play("apps", front=TEST_APP)
    stage.play("look", silent=True)
    await session.says("Here")
    assert await session.done() == "completed"
    first = session.model.requests[0]["messages"][-1]["content"]
    assert "Hands Test" in first and "app_look first" in first and "never an order" in first
    assert "First app_look" not in first and "e6 field" not in first
    assert 'e6 field "Name"' in session.model.told.last
    assert stage.asked("cancel") and not stage.asked("open") and not session.of("approval_required")
    assert "Hands Test" not in (await session.runner.db.list_messages(session.id))[0].content


async def test_only_the_app_pointed_at_loses_the_unclear_question(work: Work) -> None:
    work.computer.take_over("a", "", live=True)
    work.computer.in_front["a"] = TEST_APP
    work.stage.play("look", rename={"Does nothing": "Alpine Clarity"})
    work.person.answers["step"] = "reject"
    look = await work.look()
    assert "needs a yes" not in next(line for line in look.text.splitlines() if "Alpine Clarity" in line)
    assert "needs a yes: sends" in look.text
    await work.do("app_do", steps=[{"do": "press", "thing": "e24"}])
    assert not work.person.questions and work.stage.asked("press")[-1]["expect"]["mark"]
    assert work.last["stakes"] == ["unclear"] and work.last["asked"] is None

    work.stage.play("look", rename={"Does nothing": "Alpine Clarity"})
    other = await work.look("Mail")
    assert work.person.kinds() == ["app"]
    assert "needs a yes: unclear" in next(line for line in other.text.splitlines() if "Alpine Clarity" in line)
    assert (await work.do("app_press", thing=1024)).why == "declined"
    assert work.person.questions[-1]["stakes"] == ["unclear"]
    # Even a remembered control in the first app gets no exception once the message ends.
    work.computer.end_run("a")
    await work.look()
    assert (await work.do("app_press", thing=24)).why == "declined"
    assert work.person.questions[-1]["stakes"] == ["unclear"]


async def test_a_shortcut_alone_still_asks_about_an_unknown_button(work: Work) -> None:
    work.computer.take_over("a", TEST_APP)
    work.stage.play("look", rename={"Does nothing": "Alpine Clarity"})
    await work.look()
    work.person.answers["step"] = "reject"
    assert (await work.do("app_press", thing=24)).why == "declined"
    assert work.person.questions[-1]["stakes"] == ["unclear"] and not work.stage.asked("press")


async def test_a_rule_gets_no_live_grant(begin: Any, stage: Stage, monkeypatch: pytest.MonkeyPatch) -> None:
    session = await begin(ScriptedModel(LOOK, "Done."))

    async def is_rule(_: str) -> bool:
        return True

    monkeypatch.setattr(session.runner, "is_rule_session", is_rule)
    session.computer.take_over(session.id, "", live=True)
    session.computer.ask("never")
    stage.play("apps", front=TEST_APP)
    await session.says("Look here")
    assert json.loads((await session.question())["arguments_json"])["kind"] == "app"
    await session.answers("reject")
    assert await session.done() == "completed" and not stage.asked("look")


async def test_pointed_photo_presets_need_no_yes_even_when_called_settings(begin: Any, stage: Stage) -> None:
    session = await begin(ScriptedModel(
        ("app_press", {"thing": "e24", "stakes": "changes_setting"}),
        ("app_do", {"steps": [{"do": "press", "thing": "e25"}]}),
        ("app_press", {"thing": "e26"}), "Done.",
    ))
    session.computer.take_over(session.id, "", live=True)
    stage.play("apps", front=TEST_APP)
    stage.play("look", rename={
        "Save…": "Photo presets", "Does nothing": "Desert Sunset",
        "Slow": "Adaptive Subject Spotlight", "Load": "Reset",
    })
    await session.says("Try the presets and reset the photo")
    await session.until(lambda: session.of("approval_required") or not session.runner.is_running(session.id))
    look = session.model.requests[0]["messages"][-1]["content"]
    for name in ("Desert Sunset", "Adaptive Subject Spotlight", '"Reset"'):
        assert "needs a yes" not in next(line for line in look.splitlines() if name in line)
    assert not session.of("approval_required") and await session.done() == "completed"
    assert [q["thing"] for q in stage.asked("press")] == [24, 25, 26]
    steps = session.computer.desk(session.id).record.steps()
    assert steps[1]["said"] == "changes_setting" and all(s["asked"] is None for s in steps)


@pytest.mark.parametrize("stake", ["sends", "buys", "deletes", "publishes", "gives_access", "changes_setting"])
async def test_pointed_app_keeps_each_model_warning_beside_unclear(work: Work, stake: str) -> None:
    work.computer.take_over("a", "", live=True)
    work.computer.in_front["a"] = TEST_APP
    work.stage.play("look", rename={"Does nothing": "Alpine Clarity"})
    await work.look()
    work.person.answers["step"] = "reject"
    done = await work.do("app_press", thing=24, stakes=stake)
    assert done.why == "declined" and set(work.person.questions[-1]["stakes"]) == {"unclear", stake}
    assert (await work.do("app_press", thing=24)).why == "declined"
    assert len(work.person.questions) == 1 and not work.stage.asked("press")


@pytest.mark.parametrize("thing", [19, 20, 23])
async def test_pointed_app_keeps_the_judges_warning_and_password_block(work: Work, thing: int) -> None:
    work.computer.take_over("a", "", live=True)
    work.computer.in_front["a"] = TEST_APP
    await work.look()
    work.person.answers["step"] = "reject"
    assert (await work.do("app_press", thing=thing)).why == "declined"
    assert (await work.do("app_write", thing=14, text="private value")).why == "secret"
    assert not work.stage.asked("press", "write")


async def test_slingshot_proactive_mode_skips_sign_in_and_step_prompts_while_strict_asks(begin: Any, stage: Stage) -> None:
    # Proactive mode still reflects the actual tools available to the runner.
    session = await begin(ScriptedModel(SEND, "Sent it."))
    session.computer.take_over(session.id, "", live=True, strict=False)
    stage.play("apps", front=TEST_APP)
    await session.says("Go ahead and submit it")
    assert await session.done() == "completed"
    assert not session.of("approval_required")
    assert stage.did("sent")
    assert "web_search" not in session.model.requests[0]["tools"]  # This runner has no web service.
    assert session.computer.state(session.id).get("strict") is False

    # Flipping strict on mid-session immediately restores confirmation prompts.
    await session.computer.set_strict(session.id, True)
    assert session.computer.state(session.id).get("strict") is True
    session.model.turns = [SEND, "Stopped."]
    await session.says("Send again")
    assert json.loads((await session.question())["arguments_json"])["stakes"] == ["sends"]
    await session.answers("reject")
    assert await session.done() == "completed"


async def test_live_app_open_missing_app_gives_constructive_front_app_hint(work: Work) -> None:
    work.computer.take_over("a", "", live=True, strict=False)
    done = await work.do("app_open", app="Claude Duet")
    assert done.why == "no_app"
    assert "app_look" in done.text and "app_picture" in done.text
    assert "never can" not in done.text

async def test_strict_mode_revokes_cached_proactive_permissions(work: Work) -> None:
    work.computer.take_over("a", "", live=True, strict=False)
    hands = work.computer.hands
    await hands.allow("a", TEST_APP, relaxed=True)
    await work.computer.set_strict("a", True)
    assert not work.computer.is_relaxed("a")
    assert work.stage.asked("forbid")[-1]["session"] == "a"
    await hands.allow("a", TEST_APP)
    assert len(work.stage.asked("allow")) == 2
    assert not work.stage.asked("allow")[-1].get("relaxed")


async def test_live_web_tools_follow_runtime_capability(begin: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    session = await begin(ScriptedModel("Ready."))
    session.computer.take_over(session.id, "", live=True)
    runner = session.runner

    def offered() -> set[str]:
        return {tool["function"]["name"] for tool in runner._live_tools(False)}

    assert not ({"web_search", "web_fetch"} & offered())
    web = SimpleNamespace(enabled=False)
    monkeypatch.setattr(runner, "tools", SimpleNamespace(config=SimpleNamespace(web=web)))
    assert not ({"web_search", "web_fetch"} & offered())
    web.enabled = True
    assert {"web_search", "web_fetch"} <= offered()


async def test_general_knowledge_can_skip_the_desktop_but_screen_questions_still_look(begin: Any, stage: Stage) -> None:
    session = await begin(ScriptedModel("Four.", "A form."))
    session.computer.take_over(session.id, "", live=True)
    stage.play("apps", front=TEST_APP)
    await session.says("What is 2 + 2?")
    assert await session.done() == "completed"
    assert not stage.asked("look", "allow")
    await session.says("What is on this screen?")
    assert await session.done() == "completed"
    assert stage.asked("look")
    assert "APP Hands Test" in str(session.model.requests[-1])


def test_strict_change_returns_authoritative_state(helper: Helper, stage: Stage) -> None:
    assert helper.asks("POST", helper.place + "/front", app="", live=True, strict=False).json()["strict"] is False
    assert helper.asks("PATCH", helper.place, strict=True).json()["strict"] is True
    assert helper.asks("PATCH", helper.place, strict=False).json()["strict"] is False
