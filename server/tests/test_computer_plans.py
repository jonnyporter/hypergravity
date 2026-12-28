"""Several steps in another app from one answer of the model."""

from __future__ import annotations

import pytest

from hypergravity_server.computer.looks import named
from hypergravity_server.computer.tools import MOST_AT_ONCE, checked
from test_computer import Work, computer, stage, until, work  # noqa: F401

pytestmark = pytest.mark.asyncio

FORM = [
    {"do": "write", "thing": "e6", "text": "Jane Miller"},
    {"do": "write", "name": "Email", "text": "jane@example.com"},
    {"do": "write", "thing": 10, "text": "12.50"},
    {"do": "press", "name": "Paid"},
]


async def test_a_whole_form_with_one_answer(work: Work) -> None:
    await work.look()
    done = await work.do("app_do", steps=FORM)
    assert done.status == "OK" and done.text.startswith("OK All 4 steps are done.")
    # Only what is different in the end, once.
    assert '~ e6 field "Name" = "" -> "Jane Miller"' in done.text and '= "0" -> "12.50"' in done.text
    assert done.text.count("Jane Miller") == 1 and "write" not in done.text
    things = work.stage.things()
    assert (things["Name"], things["Email"], things["Amount"]) == ("Jane Miller", "jane@example.com", "12.50")
    # In the record each of them is a step of its own.
    steps = work.computer.desk("a").record.steps()[-4:]
    assert [step["do"] for step in steps] == ["write", "write", "write", "press"]
    assert {step["call"] for step in steps} == {"c2"} and steps[1]["thing"]["name"] == "Email"


async def test_nobody_waits_between_the_steps(work: Work) -> None:
    await work.look()
    looks = len(work.stage.asked("look"))
    await work.do("app_do", steps=FORM)
    done = work.stage.asked("write", "press")
    # The last one waits until the window rests, and is the one with the picture.
    assert [step.get("quick") for step in done] == [True, True, True, None]
    assert [bool(step["files"].get("picture_after")) for step in work.computer.desk("a").record.steps()[-4:]] == [False, False, False, True]
    # What was read after a step is what is there before the next one.
    assert len(work.stage.asked("look")) == looks + 1
    await work.do("app_write", thing=6, text="Joe")
    assert len(work.stage.asked("look")) == looks + 2 and "quick" not in work.stage.asked("write")[-1]


async def test_it_ends_at_the_first_that_goes_wrong(work: Work) -> None:
    await work.look()
    done = await work.do("app_do", steps=[FORM[0], {"do": "press", "thing": "e999"}, FORM[2]])
    assert done.status == "ERROR" and "There is no e999" in done.text
    assert "1 write e6: OK" in done.text and "Not done: the last 1 of 3 steps." in done.text
    assert work.stage.things()["Amount"] == "0" and "Jane Miller" in done.text
    # Nothing came of it, so what was planned after it is in doubt.
    done = await work.do("app_do", steps=[{"do": "press", "name": "Does nothing"}, FORM[2]])
    assert done.status == "NO_CHANGE" and work.stage.things()["Amount"] == "0"


async def test_what_is_serious_is_asked_in_the_middle(work: Work) -> None:
    await work.look()
    asked = len(work.person.questions)
    done = await work.do("app_do", steps=[*FORM, {"do": "press", "name": "Send"}])
    assert len(work.person.questions) == asked + 1
    assert done.status == "OK" and "The person said yes." in done.text and work.stage.did("sent")


async def test_a_no_ends_it(work: Work) -> None:
    await work.look()
    work.person.answers["step"] = "reject"
    done = await work.do("app_do", steps=[FORM[0], {"do": "press", "name": "Send"}, FORM[2]])
    assert done.status == "BLOCKED" and done.why == "declined" and not work.stage.did("sent")
    assert work.stage.things()["Amount"] == "0"


async def test_a_password_ends_it(work: Work) -> None:
    await work.look()
    done = await work.do("app_do", steps=[{"do": "write", "name": "Password", "text": "x"}, FORM[0]])
    assert done.why == "secret" and work.stage.things()["Name"] == ""


async def test_a_sheet_that_comes_up_is_answered_first(work: Work) -> None:
    await work.look()
    done = await work.do("app_do", steps=[FORM[0], {"do": "press", "name": "Save"}, FORM[2]])
    assert done.status == "ERROR" and "has to be answered first" in done.text and "not done" in done.text
    assert work.stage.things()["Amount"] == "0"


async def test_words_that_fit_nothing_or_several(work: Work) -> None:
    await work.look()
    done = await work.do("app_do", steps=[{"do": "press", "name": "No such thing"}])
    assert done.status == "ERROR" and 'nothing called "No such thing"' in done.text
    look = {"things": [
        {"n": 1, "role": "button", "name": "Save", "states": []}, {"n": 2, "role": "button", "name": "Save as…", "states": []},
        {"n": 3, "role": "field", "name": "Name:", "states": []}, {"n": 4, "role": "text", "name": "Name", "states": []},
        {"n": 5, "role": "button", "name": "Row", "states": ["disabled"]}, {"n": 6, "role": "button", "name": "Row", "states": []},
    ]}
    assert [thing["n"] for thing in named(look, "save", "app_press")] == [1]
    assert [thing["n"] for thing in named(look, "Sav", "app_press")] == [1, 2]
    assert [thing["n"] for thing in named(look, "name", "app_write")] == [3]
    assert [thing["n"] for thing in named(look, "row", "app_press")] == [6]
    assert named(look, " ", "app_press") == []


async def test_a_plan_can_begin_with_the_app(work: Work) -> None:
    done = await work.do("app_do", steps=[{"do": "look", "app": "Hands Test"}, *FORM])
    assert done.status == "OK" and "Jane Miller" in done.text
    assert work.stage.things()["Name"] == "Jane Miller"


async def test_the_words_of_a_plan() -> None:
    given = checked("app_do", {"steps": '[{"do": "click", "thing": 4}, {"do": "app_write", "name": "Title", "text": "a"}, {"do": "wait", "name": "Done"}]'})
    assert given["steps"] == [
        {"tool": "app_press", "given": {"thing": "e4"}},
        {"tool": "app_write", "given": {"text": "a", "name": "Title"}},
        {"tool": "app_wait", "given": {"text": "Done", "seconds": 10}},
    ]
    for steps, hint in (
        ([], "needs 'steps'"), ([{"do": "press"}], "Step 1: app_press needs"), ([{"do": "script", "text": "x"}], "'do' must be one of"),
        (["press"], "must be an object"), ([{"do": "press", "thing": "e1"}] * (MOST_AT_ONCE + 1), "at most"),
    ):
        with pytest.raises(ValueError, match=hint):
            checked("app_do", {"steps": steps})


async def test_it_takes_over_the_mac(work: Work) -> None:
    work.computer.take_over("a", "com.example.expenses-test")
    assert "gave you this Mac" in work.computer.prompt("a")
    assert "app_do" in {tool["function"]["name"] for tool in work.computer.definitions("a", can_see=False)}
    work.computer.in_front["a"] = "Hands Test"
    # Without a name it is the app that the person has in front.
    done = await work.do("app_look")
    assert done.status == "OK" and "Hands Test" in done.text
    assert [watch.get("front") for watch in work.stage.asked("watch")] == [True]
    await work.do("app_do", steps=[*FORM, {"do": "press", "name": "Send"}])
    # Their hand on the mouse for the answer is no sign to stop.
    assert len(work.stage.asked("go_on")) >= 1
    # While work in apps is off, nothing is said about it either.
    work.computer.switch("a", False)
    assert not work.computer.is_in_front("a") and work.computer.prompt("a") == ""
    work.computer.switch("a", True)
    # The next message, which may come from a phone, does not get it.
    work.computer.end_run("a")
    await until(lambda: not work.computer.desk("a").is_working)
    await work.do("app_look", app="Hands Test")
    assert work.stage.asked("watch")[-1].get("front") is None and "gave you this Mac" not in work.computer.prompt("a")


async def test_even_a_quick_named_step_is_bound_to_the_window(work: Work) -> None:
    await work.look()
    work.stage.play("press", change={"Email": "new@example.com"})
    done = await work.do("app_do", steps=[FORM[0], FORM[3]])
    assert done.status == "OK"
    presses = work.stage.asked("press")
    assert len(presses) == 2 and presses[0]["expect"]["mark"] != presses[1]["expect"]["mark"]
    assert work.stage.things()["Paid"] == ["on"]
    assert len(work.stage.asked("look")) == 3
