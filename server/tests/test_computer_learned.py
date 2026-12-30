"""The example in the next prompt has no authority and no old entries."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from support.fake_hands import LOOKS, MAIL, TEST_APP, Stage
from support.rights import has_rights, open_to_others
from support.scripted_model import ScriptedModel, Told
from test_computer_session import KEY, Helper, begin, helper, stage  # noqa: F401

from hypergravity_server.computer.learned import Learned, words


def report(name: str, *, learned: bool = False, send: bool = False) -> tuple[str, dict[str, Any]]:
    return "app_do", {
        "learned": learned,
        "steps": [{"do": "write", "name": "Name", "text": name}, {"do": "press", "name": "Send" if send else "Paid"}],
        "then": {"name": "Name", "value": name, "say": "The name changed."},
    }


async def test_the_second_request_gets_one_blank_example_and_one_answer(begin: Any, stage: Stage, tmp_path: Path) -> None:
    open_to_others(tmp_path)

    def again(told: Told) -> tuple[str, dict[str, Any]]:
        example = told.messages[-1]["content"].split("Optional learned app_do example.")[1]
        assert '"name": "Name"' in example and '"text": ""' in example and '"name": "Paid"' in example
        assert "Alice" not in example and "press Send" not in example
        return report("Bob", learned=True)

    model = ScriptedModel(report("Alice"), again)
    session = await begin(model)
    computer = session.computer
    computer.take_over(session.id, TEST_APP)
    await session.says("Fill out the expense report for Alice")
    assert await session.done() == "completed"
    file = computer.learned.file
    assert has_rights(file, 0o600)
    assert not any(word in file.read_text() for word in ["expense", "Alice", "Name", "Paid", "name changed"])
    computer.learned = Learned(file)
    assert len(computer.learned.rows()) == 1
    assert not computer.learned.offer(MAIL, words("expense report"))
    assert not computer.learned.offer(TEST_APP, words("another report"))
    computer.take_over(session.id, TEST_APP)
    await session.says("The expense report like yesterday for Bob")
    assert await session.done() == "completed"
    assert len(model.requests) == 2 and stage.things()["Name"] == "Bob"
    assert len(computer.learned.rows()) == 1
    assert all(q["expect"]["mark"] for q in stage.asked("write", "press"))


@pytest.mark.parametrize("reason", ["wrong name", "removed", "missing"])
async def test_an_example_stops_before_an_unmatched_step(begin: Any, stage: Stage, reason: str) -> None:
    def again(told: Told) -> tuple[str, dict[str, Any]]:
        if reason == "removed":
            session.computer.learned.forget(session.computer.learned.rows()[0]["id"])
        tool, plan = report("Bob", learned=True)
        if reason == "wrong name":
            plan["steps"][0]["name"] = "Nam"
        if reason == "missing":
            stage.play("look", rename={"Name": "Name of employee"})
        return tool, plan

    session = await begin(ScriptedModel(report("Alice"), again, "Check the window."))
    for _ in range(2):
        session.computer.take_over(session.id, TEST_APP)
        await session.says("The expense report")
        assert await session.done() == "completed"
    assert len(stage.asked("write")) == len(stage.asked("press")) == 1
    assert not stage.asked("scroll", "wait_for")
    assert len(session.model.requests) == 3


@pytest.mark.parametrize("case", ["different app", "empty", "shorter"])
async def test_an_unmatched_example_runs_the_ordinary_plan(begin: Any, stage: Stage, case: str) -> None:
    app = MAIL if case == "different app" else TEST_APP
    name = "" if case == "empty" else "Bob"
    tool, plan = report(name, learned=True)
    if case == "shorter":
        plan["steps"].pop()
    session = await begin(ScriptedModel(report("Alice"), (tool, plan)))
    for target in (TEST_APP, app):
        session.computer.take_over(session.id, target)
        await session.says("The expense report")
        assert await session.done() == "completed"
    assert len(session.model.requests) == 2
    assert len(stage.asked("write")) == 2 and stage.things(app)["Name"] == name
    assert len(stage.asked("press")) == (1 if case == "shorter" else 2)
    assert not stage.asked("scroll", "wait_for")
    result = (await session.calls())[-1].output
    assert result.startswith(f"OK All {len(plan['steps'])} steps") and "The example was not used." in result


async def test_a_missing_example_cannot_turn_a_partial_name_into_a_press(begin: Any, stage: Stage) -> None:
    tool, plan = report("Bob", learned=True)
    plan["steps"][1]["name"] = "Pai"
    session = await begin(ScriptedModel((tool, plan), "Check the button."))
    session.computer.take_over(session.id, TEST_APP)
    await session.says("Expense report")
    assert await session.done() == "completed"
    assert stage.things()["Name"] == "Bob" and not stage.asked("press", "scroll", "wait_for")
    assert len(session.model.requests) == 2 and "exact match" in session.model.told.last


async def test_an_unmatched_example_still_asks_before_sending(begin: Any, stage: Stage) -> None:
    session = await begin(ScriptedModel(report("Bob", learned=True, send=True), "Stopped."))
    session.computer.take_over(session.id, TEST_APP)
    await session.says("Expense report")
    assert json.loads((await session.question())["arguments_json"])["stakes"] == ["sends"]
    await session.answers("reject")
    assert await session.done() == "completed"
    assert not stage.did("sent") and not stage.asked("press")
    assert "The example was not used." in session.model.told.last


@pytest.mark.parametrize("why", ["code", "secret", "uncertain", "no proof"])
async def test_private_or_unproven_tasks_are_not_learned(begin: Any, stage: Stage, tmp_path: Path, why: str) -> None:
    tool, plan = report("Alice")
    if why == "no proof":
        del plan["then"]
    if why == "uncertain":
        stage.play("press", notes=["changed_by_app"])
    session = await begin(ScriptedModel((tool, plan), "Check the window."))
    if why == "secret":
        secret = "a-private-billing-key"
        (tmp_path / "project" / ".env").write_text(f"BILLING_TOKEN={secret}\n")
        stage.play("look", change={"Email": secret})
    session.computer.take_over(session.id, TEST_APP)
    await session.says("Expense report with code 123456" if why == "code" else "Expense report")
    assert await session.done() == "completed"
    assert not session.computer.learned.file.exists()


def example(learned: Learned) -> None:
    look = json.loads((LOOKS / "form.json").read_text())
    by_name = {thing["name"]: thing for thing in look["things"]}
    learned.remember(TEST_APP, words("expense report"), [("write", look, by_name["Name"]), ("press", look, by_name["Send"])])


async def test_a_learned_send_still_asks_before_sending(begin: Any, stage: Stage) -> None:
    session = await begin(ScriptedModel(report("Alice", learned=True, send=True), "Stopped."))
    example(session.computer.learned)
    session.computer.take_over(session.id, TEST_APP)
    await session.says("Expense report")
    assert json.loads((await session.question())["arguments_json"])["stakes"] == ["sends"]
    await session.answers("reject")
    assert await session.done() == "completed"
    assert not stage.did("sent") and not stage.asked("press")


def test_only_this_mac_can_list_and_delete_an_example(helper: Helper) -> None:
    learned = helper.computer.learned
    example(learned)
    path = "/api/computer/learned"
    row, = helper.asks("GET", path).json()["learned"]
    assert row == {"app": TEST_APP, "id": learned.items[0].id, "saved": learned.items[0].saved, "steps": ["write field", "press button"]}
    one = path + "/" + row["id"]
    phone = TestClient(helper.client.app, client=("192.168.1.20", 50000))
    assert phone.get(path, headers=KEY).status_code == 403
    assert phone.delete(one, headers=KEY).status_code == 403
    assert len(learned.rows()) == 1
    assert helper.asks("DELETE", one).json() == {"learned": []}
    assert not Learned(learned.file).rows()


@pytest.mark.parametrize("change", ["renamed", "deleted", "ambiguous"])
async def test_a_change_during_approval_cannot_press_the_old_button(begin: Any, stage: Stage, change: str) -> None:
    session = await begin(ScriptedModel(report("Alice", learned=True, send=True), "Please check."))
    learned = session.computer.learned
    example(learned)
    session.computer.take_over(session.id, TEST_APP)
    await session.says("Expense report")
    await session.question()
    if change == "deleted":
        learned.forget(learned.items[0].id)
    else:
        stage.play("press", rename={"Send": "Send again"} if change == "renamed" else {"Paid": "Send"})
    await session.answers("approve")
    assert await session.done() == "completed"
    assert not stage.did("sent") and len(session.model.requests) == 2
    assert not stage.asked("scroll", "wait_for")


def test_private_or_damaged_examples_cannot_supply_a_plan(tmp_path: Path) -> None:
    file = tmp_path / "learned.json"
    learned = Learned(file)
    look = json.loads((LOOKS / "form.json").read_text())
    name = next(t for t in look["things"] if t["name"] == "Name")
    for changes in ({"is_web": True}, {"is_secret": True}, {"name": "OTP"}, {"name": "123456"}, {"name": "(hidden: key)"}):
        changed = {**name, **changes}
        learned.remember(TEST_APP, words("expense report"), [("write", {**look, "things": [changed]}, changed)])
    assert not file.exists()
    example(learned)
    row = learned.items[0].model_dump()
    for data in ["{", json.dumps([{**row, "terms": ["private words"]}]), json.dumps([{**row, "steps": [{"do": "keys"}]}])]:
        file.write_text(data)
        assert not Learned(file).rows()


async def test_the_next_button_must_still_have_its_whole_name(begin: Any, stage: Stage) -> None:
    model = ScriptedModel(report("Alice"), report("Bob", learned=True), "Please check the new button.")
    session = await begin(model)
    session.computer.take_over(session.id, TEST_APP)
    await session.says("Expense report")
    assert await session.done() == "completed"
    stage.play("write", rename={"Paid": "Paid last month"})
    session.computer.take_over(session.id, TEST_APP)
    await session.says("Expense report again")
    assert await session.done() == "completed"
    assert stage.things()["Name"] == "Bob"
    assert len(stage.asked("press")) == 1
    assert len(model.requests) == 3 and "exact match" in model.told.last
    assert not stage.asked("scroll", "wait_for")


async def test_forgetting_while_secure_input_is_on_cancels_the_retry(begin: Any, stage: Stage) -> None:
    session = await begin(ScriptedModel(report("Alice", learned=True, send=True), "Stopped."))
    learned = session.computer.learned
    example(learned)
    stage.play("write", secure=1)
    session.computer.take_over(session.id, TEST_APP)
    await session.says("Expense report")
    await session.until(lambda: stage.asked("write"))
    learned.forget(learned.items[0].id)
    assert await session.done() == "completed"
    assert len(stage.asked("write")) == 1 and stage.things()["Name"] != "Alice"
    assert not stage.asked("press") and not learned.rows()
