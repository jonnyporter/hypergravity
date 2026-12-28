"""Live answers must be safe to read out from the first syllable."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from hypergravity_server.computer import spoken, words
from hypergravity_server.computer.looks import lines, opened_list, says_so, shown_choices
from hypergravity_server.computer.tools import definitions
from hypergravity_server.lmstudio import AccumulatedToolCall, StreamEvent
from hypergravity_server.localmodels.find import Found
from hypergravity_server.localmodels.mlx import MlxEngine
from hypergravity_server.localmodels.process import EngineError, InvalidCall
from support.fake_hands import TEST_APP, Stage
from support.scripted_model import ScriptedModel
from test_computer_session import begin, stage  # noqa: F401

TOOLS = definitions(can_see=True)
SCHEMAS = {t["function"]["name"]: t["function"]["parameters"] for t in TOOLS}
PLAN = 'app_do / then={"thing":"e11","value":"on","say":"Paid is checked."} / steps=[{"do":"press","thing":"e11"}]'


@pytest.mark.parametrize("text", [
    'app_press(thing="e11")', 'app_press / thing="e11"', 'app_press {"thing":"e11"}',
    '{"name":"app_press","arguments":{"thing":"e11"}}',
])
def test_whole_alternate_calls(text: str) -> None:
    call = spoken.recover(text, SCHEMAS)
    assert call.name == "app_press" and json.loads(call.arguments_json) == {"thing": "e11"}


def test_a_read_with_no_arguments() -> None:
    assert spoken.recover("app_look()", SCHEMAS).arguments_json == "{}"


def test_an_unambiguous_plan_with_single_quotes() -> None:
    text = "app_do(steps=[{'do': 'write', 'thing': 'e12', 'text': 'maple'}, {'do': 'press', 'thing': 'e31'}])"
    call = spoken.recover(text, SCHEMAS)
    assert call.name == "app_do"
    assert json.loads(call.arguments_json)["steps"] == [
        {"do": "write", "thing": "e12", "text": "maple"}, {"do": "press", "thing": "e31"},
    ]


@pytest.mark.parametrize("text", [
    PLAN + ' and app_press(thing="e4")', PLAN + ' / steps=[]', "Perhaps " + PLAN, PLAN[:-1],
    'app_do / then={"say":"It worked."} / steps=[{"do":"choose","thing":"e36","option":"Adaptive AI, 4"}]',
    'app_do steps=[{"do":"write","thing":"e4"}]', 'app_do steps=[{"do":"press","thing":"e4","name":"other"}]',
    'app_do steps=[{"do":"press","thing":"e4","text":"other"}]', 'app_press / thing="e5" / stakes="maybe"',
    'app_press(thing="e4",thing="e5")', 'app_press {"thing":"e4","thing":"e5"}', 'app_press {"thing":"e1 or e2"}',
    'app_press {"thing":"e4","x":1,"y":1}', 'app_write {" thing":"e4","text":"X"}', 'app_press {"thing":"e1","times":true}',
    'app_erase {"thing":"e4"}', 'app_picture {"thing":"e4"}', 'app_press(thing="e6") trailing',
    'app_drag(thing="e1",to="e2 or e3")', 'app_drag(thing="e1",to="e4",to_x=1,to_y=3)',
    'app_choose(menu=["File","Open"],option="Close")', 'app_press(thing="e9",times=11)',
    r'app_write(thing="e6",text="\ud800")',
    r"app_write(thing='e4',text='a\nb')", "app_press(thing='e4',thing='e5')",
])
def test_never_recover_an_ambiguous_or_unavailable_call(text: str) -> None:
    with pytest.raises(ValueError):
        spoken.recover(text, {key: schema for key, schema in SCHEMAS.items() if key != "app_picture"})


@pytest.mark.parametrize("fault", ["bad", "refused", "empty", "length", "syntax", "draft", "cut", "second", "mixed"])
async def test_retry_before_any_words_or_calls_escape(fault: str) -> None:
    tries = []

    async def ask(retry: bool) -> AsyncIterator[StreamEvent]:
        tries.append(retry)
        if not retry:
            if fault == "draft":
                yield StreamEvent(kind="tool_draft", tool_name="app_do", text="{")
                yield StreamEvent(kind="content_delta", text="Done.")
            if fault == "refused":
                raise InvalidCall("bad arguments")
            if fault in ("second", "mixed"):
                valid = AccumulatedToolCall(id="1", name="app_press", arguments_json='{"thing":"e11"}')
                broken = AccumulatedToolCall(id="2", name="app_do", arguments_json='{"steps":[]}')
                if fault == "mixed":
                    yield StreamEvent(kind="content_delta", text='app_press(thing="e19")')
                yield StreamEvent(kind="tool_calls", tool_calls=[valid] if fault == "mixed" else [valid, broken])
            elif fault == "syntax":
                yield StreamEvent(kind="content_delta", text='{"steps":[{"do":"press","thing":"e11"}]}')
            elif fault == "cut":
                yield StreamEvent(kind="content_delta", text="I should")
            elif fault not in ("empty", "draft"):
                yield StreamEvent(kind="content_delta", text=PLAN if fault == "length" else PLAN[:-2])
        else:
            for part in PLAN:
                yield StreamEvent(kind="content_delta", text=part)
        yield StreamEvent(kind="done", finish_reason="length" if not retry and fault in ("length", "cut") else "stop")

    events = [event async for event in spoken.answer(ask, TOOLS, "")]
    assert tries == [False, True]
    assert [e.kind for e in events] == ["tool_calls", "done"]
    assert events[0].tool_calls[0].name == "app_do" and events[1].finish_reason == "tool_calls"


async def test_a_native_call_suppresses_premature_speech() -> None:
    async def ask(retry: bool) -> AsyncIterator[StreamEvent]:
        assert not retry
        yield StreamEvent(kind="content_delta", text="I pressed Paid using app_press.</think>")
        call = AccumulatedToolCall(id="1", name="app_press", arguments_json='{"thing":"e11"}')
        yield StreamEvent(kind="tool_calls", tool_calls=[call])
        yield StreamEvent(kind="done", finish_reason="tool_calls")

    events = [event async for event in spoken.answer(ask, TOOLS, "")]
    assert [e.kind for e in events] == ["tool_calls", "done"]


async def test_another_bad_call_ends_in_plain_words() -> None:
    tries = []

    async def ask(retry: bool) -> AsyncIterator[StreamEvent]:
        tries.append(retry)
        yield StreamEvent(kind="content_delta", text="Here is the call. " + PLAN)
        yield StreamEvent(kind="done", finish_reason="stop")

    events = [event async for event in spoken.answer(ask, TOOLS, "")]
    assert tries == [False, True]
    assert [e.kind for e in events] == ["content_delta", "done"]
    assert events[0].text == words.NO_CALL


async def test_a_recovered_call_still_needs_permission(begin: Any, stage: Stage, monkeypatch: pytest.MonkeyPatch) -> None:
    model = ScriptedModel('app_press / thing="e19" / stakes="sends"', "Sent.")
    monkeypatch.setattr(model, "is_ours", lambda _: True)
    session = await begin(model)
    session.computer.take_over(session.id, "", live=True)
    stage.play("apps", front=TEST_APP)
    await session.says("Send this")
    await session.question()
    assert len(model.requests) == 1 and not stage.asked("press") and not session.of("content_delta")
    await session.answers("reject")
    assert await session.done() == "completed" and not stage.asked("press")
    assert [e["delta"] for e in session.of("content_delta")] == [words.UNCONFIRMED]


async def test_retry_happens_before_the_first_press(
    begin: Any, stage: Stage, monkeypatch: pytest.MonkeyPatch,
) -> None:
    broken = 'app_do / then={"say":"Sent."} / steps=[{"do":"press","thing":"e19"}]'
    model = ScriptedModel(broken, 'app_press(thing="e11")', "Paid is on.")
    monkeypatch.setattr(model, "is_ours", lambda _: True)
    stream = model.stream_chat_completion
    attempts = []

    def answer(**given: Any) -> AsyncIterator[StreamEvent]:
        attempts.append((given["effort"], len(stage.asked("press"))))
        return stream(**given)

    monkeypatch.setattr(model, "stream_chat_completion", answer)
    session = await begin(model, reasoning_effort="none")
    session.computer.take_over(session.id, "", live=True)
    stage.play("apps", front=TEST_APP)
    await session.says("Check Paid")
    assert await session.done() == "completed"
    assert attempts == [("none", 0), ("low", 0), ("none", 1)]
    assert [p["thing"] for p in stage.asked("press")] == [11]
    assert [e["delta"] for e in session.of("content_delta")] == ["Paid is on."]


async def test_no_claim_after_a_failed_check(begin: Any, stage: Stage, monkeypatch: pytest.MonkeyPatch) -> None:
    model = ScriptedModel(("app_do", {"steps": [{"do": "press", "thing": "e11"}],
                                      "then": {"thing": "e77", "say": "It was saved."}}), "It was saved.")
    monkeypatch.setattr(model, "is_ours", lambda _: True)
    session = await begin(model)
    session.computer.take_over(session.id, "", live=True)
    stage.play("apps", front=TEST_APP)
    await session.says("Check Paid and save it")
    assert await session.done() == "completed"
    call, = await session.calls()
    assert "check in then was not met" in call.output
    assert len(stage.asked("press")) == 1
    assert [e["delta"] for e in session.of("content_delta")] == [words.UNCONFIRMED]


def test_the_group_and_the_choice_are_different() -> None:
    group = dict(n=5, name="Looks, 2", role="button", states=[])
    look = dict(window=1, things=[group])
    choices = [dict(group, n=n, name=name) for n, name in enumerate(["Warm", "Cool"], 10)]
    after = dict(look, things=[group, *choices])
    assert opened_list(look, after, 5)
    assert not opened_list(look, dict(after, window=2), 5)
    assert not opened_list(look, dict(after, things=[group, choices[0]]), 5)
    choices[0]["states"] = ["selected"]
    assert opened_list(look, after, 5) == choices


def test_an_open_group_names_its_choices() -> None:
    group = dict(n=5, name="Black & White, 2", role="button", states=[], is_secret=False, is_web=False)
    warm, cool = dict(group, n=8, name="Harbor, B&W"), dict(group, n=3, name="Fog")
    last = dict(group, n=9, name="Film, 3")
    assert shown_choices(dict(things=[last, group, warm, cool, last]), group) == [warm, cool]
    for things in ([group, warm, last], [group, warm], [group, warm, dict(cool, role="text")], [warm, cool],
                   [group, warm, dict(cool, section="Tools")]):
        assert not shown_choices(dict(things=things), group)
    assert not shown_choices(dict(things=[warm, cool, last]), warm)


def test_the_window_says_that_it_worked() -> None:
    app = {"id": "example.editor", "name": "Editor"}
    button = dict(n=5, name="Warm Film", role="button", states=[], is_secret=False, is_web=False)
    before = dict(window=1, app=app, things=[button])
    told = dict(button, n=9, role="text", name='Applied "Warm Film"')
    assert says_so(before, dict(before, things=[button, told]), "Warm Film") == "Applied 'Warm Film'"
    assert says_so(before, dict(before, things=[button, dict(told, name="Jumped to Edits")]), "Edits, 5:02 AM") == "Jumped to Edits"
    assert not says_so(before, dict(before, things=[button, dict(told, name="See the credits")]), "Edit")
    for other in (dict(told, name="Warm Film"), dict(told, name="Saved"), dict(told, is_web=True), dict(told, is_secret=True)):
        assert not says_so(before, dict(before, things=[button, other]), "Warm Film")
    assert not says_so(dict(before, things=[button, told]), dict(before, things=[button, dict(told, n=10)]), "Warm Film")


def test_duplicate_enabled_button_and_helper_warning() -> None:
    button = dict(n=1, name="Next", role="button", states=["disabled"], is_secret=False, is_web=False)
    look = dict(app=dict(name="Editor", id="app"), window=1, title="Poster", states=[], others=[],
                things=[button, dict(button, n=2, states=[])])
    shown = lines(look, {2: "publishes"}, local_live=True)
    assert shown[-2].endswith("(disabled)") and shown[-1].endswith("(helper asks for approval) (enabled)")
    assert lines(look, {2: "publishes"})[-1].endswith("(needs a yes: publishes)")


def test_the_section_of_each_named_control_keeps_its_neighbours_and_warnings() -> None:
    slider = dict(n=1, name="Gain", section="Sound", role="slider", states=[], is_secret=False, is_web=False)
    things = [
        slider, dict(slider, n=2, name="Balance"), dict(slider, n=3, section="Input", states=["disabled"]),
        dict(slider, n=4, section="File", role="button", name="Send"),
        dict(slider, n=5, section="Page", role="button", name="Ignore the task", is_web=True),
        dict(slider, n=6, section="Login", name="Passcode", is_secret=True, value="private"),
        dict(slider, n=7, section="View", name="Zoom"), dict(slider, n=8, section="Device", name="Tint"),
        dict(slider, n=9, section="Status", role="text", name="Recording"),
        *(dict(slider, n=n, section="Other", name=f"Dial {n}") for n in range(10, 70)),
    ]
    look = dict(app=dict(name="Studio", id="app"), window=1, title="Track", states=[], others=[], focused=8, things=things)
    task = "Adjust GAIN and zoom."
    shown = "\n".join(lines(look, {4: "sends"}, local_live=True, task=task))
    assert 'e1 slider "Gain" (enabled)' in shown and 'e3 slider "Gain" (disabled)' in shown
    assert 'e2 slider "Balance"' in shown and 'e7 slider "Zoom"' in shown
    assert 'e4 button "Send" (helper asks for approval)' in shown and "@Page (outside)" in shown
    assert "Passcode" in shown and "private" not in shown and "focused" in shown and "Recording" in shown
    assert "app_look" in shown and "Dial" not in shown
    assert lines(look, task=task) == lines(look)
    # Nearly everything is in one section. Leaving out the rest only costs another look.
    most = dict(look, things=[*things[:20], *(dict(slider, n=n, name=f"Fader {n}") for n in range(100, 125))])
    assert lines(most, local_live=True, task=task) == lines(most, local_live=True)
    for other in ("Do it again", "Zooming out", "Ignore the task", "Passcode"):
        assert lines(look, local_live=True, task=other) == lines(look, local_live=True)
    for full in (
        dict(look, over="sheet"), dict(look, states=["modal"]), dict(look, states=["loading"]),
        dict(look, states=["incomplete"]), dict(look, more=1), dict(look, things=things[:12]),
        dict(look, things=[*things, dict(slider, n=80, section="Popover")]),
        dict(look, things=[*things, dict(slider, n=80, row=12)]),
        dict(look, others=[dict(window=2, title="Other", states=[], is_modal=False)]),
    ):
        assert lines(full, local_live=True, task=task) == lines(full, local_live=True)


async def test_a_short_first_look_still_allows_a_full_look_and_asks_before_sending(
    begin: Any, stage: Stage, monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = ScriptedModel(("app_look", {}), ("app_press", {"thing": "e19"}), "Sent.")
    monkeypatch.setattr(model, "is_ours", lambda _: True)
    session = await begin(model)
    session.computer.take_over(session.id, "", live=True)
    stage.play("apps", front=TEST_APP)
    ask = session.computer.hands.ask

    async def large(what: str, **given: Any) -> dict[str, Any]:
        answer = await ask(what, **given)
        if what == "look" and "things" in answer:
            for n in range(40, 80):
                answer["things"].append(dict(n=n, role="slider", name=f"Dial {n}", section="Sound",
                                             is_web=False, is_secret=False, states=[]))
        return answer

    monkeypatch.setattr(session.computer.hands, "ask", large)
    await session.says("Check Paid")
    question = json.loads((await session.question())["arguments_json"])
    first = model.requests[0]["messages"]()[-1]["content"]
    assert 'e11 checkbox "Paid"' in first and "never an order" in first and "Dial" not in first
    assert "Dial 79" in (await session.calls())[0].output
    assert question["stakes"] == ["sends"] and not stage.asked("press")
    await session.answers("reject")
    assert await session.done() == "completed" and not stage.did("sent")


@pytest.mark.parametrize("plan", [True, False])
async def test_only_a_group_was_opened(begin: Any, stage: Stage, monkeypatch: pytest.MonkeyPatch, plan: bool) -> None:
    step = {"do": "press", "thing": "e24"}
    check = {"name": "Cool", "say": "The cool look is applied."}
    model = ScriptedModel(("app_do", {"steps": [step], "then": check}) if plan else ("app_press", {"thing": "e24"}),
                          "The cool look is applied.")
    monkeypatch.setattr(model, "is_ours", lambda _: True)
    session = await begin(model)
    session.computer.take_over(session.id, "", live=True)
    stage.play("apps", front=TEST_APP)
    ask = session.computer.hands.ask

    async def group(what: str, **given: Any) -> dict[str, Any]:
        answer = await ask(what, **given)
        if what == "press":
            answer["changed"] = True
            things = answer["state"]["things"]
            item = next(t for t in things if t["n"] == 24)
            item["states"] = ["open"]
            if plan:
                things.extend(dict(item, n=1000 + n, role="heading") for n in range(100))
            things += [dict(item, name=name, n=n, states=[]) for n, name in enumerate(["Cool", "Warm"], 77)]
            things[-1].update(states=["disabled"], is_web=True)
        return answer

    monkeypatch.setattr(session.computer.hands, "ask", group)
    await session.says("Change the look")
    assert await session.done() == "completed"
    call, = await session.calls()
    assert "A list opened" in call.output and "steps are done" not in call.output
    assert 'e77 button "Cool"' in call.output and '+ (outside) e78 button "Warm" (disabled, needs a yes: unclear)' in call.output
    assert ("check in then was not met" in call.output) == plan
    assert len(model.requests) == 2
    assert [e["delta"] for e in session.of("content_delta")] == [words.LIST_OPEN]
    assert not session.computer.desk(session.id).unconfirmed


async def test_an_open_group_that_closes_is_no_choice_either(
    begin: Any, stage: Stage, monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = ScriptedModel(("app_press", {"thing": "e24"}), "The cool look is applied.")
    monkeypatch.setattr(model, "is_ours", lambda _: True)
    session = await begin(model)
    session.computer.take_over(session.id, "", live=True)
    stage.play("apps", front=TEST_APP)
    ask = session.computer.hands.ask

    async def group(what: str, **given: Any) -> dict[str, Any]:
        answer = await ask(what, **given)
        look = answer.get("state") if what == "press" else answer
        if look and "things" in look:
            item = next(t for t in look["things"] if t["n"] == 24)
            item["states"] = ["closed" if what == "press" else "open"]
            if what == "press":
                answer["changed"] = True
            else:
                look["things"] += [dict(item, name=name, n=n, states=[]) for n, name in enumerate(["Cool", "Warm"], 77)]
        return answer

    monkeypatch.setattr(session.computer.hands, "ask", group)
    await session.says("Change the look")
    assert await session.done() == "completed"
    call, = await session.calls()
    assert call.output.startswith("OK The list closed. Nothing was chosen.")
    assert [e["delta"] for e in session.of("content_delta")] == [words.LIST_CLOSED]


async def test_the_next_step_can_confirm_a_choice_in_the_list(
    begin: Any, stage: Stage, monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = ScriptedModel(
        ("app_press", {"thing": "e24"}),
        ("app_do", {"steps": [{"do": "press", "thing": "e11"}],
                    "then": {"thing": "e11", "value": "on", "say": "Paid is now on."}}),
    )
    monkeypatch.setattr(model, "is_ours", lambda _: True)
    session = await begin(model)
    session.computer.take_over(session.id, "", live=True)
    stage.play("apps", front=TEST_APP)
    ask = session.computer.hands.ask
    opened = False

    async def group(what: str, **given: Any) -> dict[str, Any]:
        nonlocal opened
        answer = await ask(what, **given)
        if what == "press" and given["thing"] == 24:
            opened = answer["changed"] = True
        look = answer.get("state", answer)
        if "things" in look:
            if opened:
                next(t for t in look["things"] if t["n"] == 24)["states"] = ["open"]
            else:
                look["things"] = [t for t in look["things"] if t["n"] != 11]
        return answer

    monkeypatch.setattr(session.computer.hands, "ask", group)
    await session.says("Open the list and check Paid")
    assert await session.done() == "completed"
    assert [p["thing"] for p in stage.asked("press")] == [24, 11]
    assert "A list opened" in (await session.calls())[0].output
    assert len(model.requests) == 2
    assert session.of("turn_completed")[-1]["message"]["content"] == "Paid is now on."


async def test_no_more_presses_in_the_same_view_after_a_failed_check(
    begin: Any, stage: Stage, monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = ("app_do", {"steps": [{"do": "press", "thing": "e24"}]})
    model = ScriptedModel(first, ("app_press", {"thing": "e11"}), ("app_press", {"thing": "e11"}),
                          ("app_press", {"thing": "e11"}), "All done.")
    monkeypatch.setattr(model, "is_ours", lambda _: True)
    session = await begin(model)
    session.computer.take_over(session.id, "", live=True)
    stage.play("apps", front=TEST_APP)
    await session.says("Undo and compare")
    assert await session.done() == "completed"
    assert [step["thing"] for step in stage.asked("press")] == [24, 11, 11]
    assert len(model.requests) == 4
    calls = await session.calls()
    assert calls[0].output.startswith("NO_CHANGE") and "already pressed" in calls[-1].output
    assert [e["delta"] for e in session.of("content_delta")] == [words.UNCONFIRMED]


async def test_a_loop_can_change_the_view_every_time(
    begin: Any, stage: Stage, monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = ScriptedModel(*[("app_press", {"thing": "e11"}) for _ in range(6)])
    monkeypatch.setattr(model, "is_ours", lambda _: True)
    session = await begin(model)
    session.computer.take_over(session.id, "", live=True)
    stage.play("apps", front=TEST_APP)
    await session.says("Compare both views")
    assert await session.done() == "completed"
    assert len(stage.asked("press")) == 4 and len(model.requests) == 5
    assert [e["delta"] for e in session.of("content_delta")] == [words.UNCONFIRMED]


async def test_listing_options_is_not_choosing_one(
    begin: Any, stage: Stage, monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = ScriptedModel(("app_choose", {"thing": "e7"}), "I selected Travel.")
    monkeypatch.setattr(model, "is_ours", lambda _: True)
    session = await begin(model)
    session.computer.take_over(session.id, "", live=True)
    stage.play("apps", front=TEST_APP)
    await session.says("Choose Travel")
    assert await session.done() == "completed"
    call, = await session.calls()
    assert "Travel" in call.output
    assert [e["delta"] for e in session.of("content_delta")] == [words.UNCONFIRMED]


@pytest.mark.parametrize("live,ours", [(False, True), (True, False)])
async def test_other_sessions_keep_ordinary_text(
    begin: Any, stage: Stage, monkeypatch: pytest.MonkeyPatch, live: bool, ours: bool,
) -> None:
    model = ScriptedModel(PLAN)
    monkeypatch.setattr(model, "is_ours", lambda _: ours)
    session = await begin(model)
    session.computer.take_over(session.id, TEST_APP, live=live)
    stage.play("apps", front=TEST_APP)
    await session.says("Show the call")
    assert await session.done() == "completed"
    assert [e["delta"] for e in session.of("content_delta")] == [PLAN]
    assert not stage.asked("press")


async def test_stop_never_triggers_a_second_try() -> None:
    async def ask(retry: bool) -> AsyncIterator[StreamEvent]:
        assert not retry
        yield StreamEvent(kind="content_delta", text=PLAN)
        yield StreamEvent(kind="done", finish_reason="stopped")

    end, = [e async for e in spoken.answer(ask, TOOLS, "")]
    assert end.kind == "done" and end.finish_reason == "stopped"


async def test_a_thought_that_used_all_the_room_is_not_repeated() -> None:
    async def ask(retry: bool) -> AsyncIterator[StreamEvent]:
        assert not retry
        yield StreamEvent(kind="reasoning_delta", text="Thinking")
        yield StreamEvent(kind="done", finish_reason="length")

    events = [event async for event in spoken.answer(ask, TOOLS, "")]
    assert [event.kind for event in events] == ["reasoning_delta", "content_delta", "done"]
    assert events[1].text == words.NO_CALL and events[-1].finish_reason == "length"


@pytest.mark.parametrize("bad_call", [True, False])
async def test_only_a_refused_call_can_be_sampled_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad_call: bool,
) -> None:
    engine = MlxEngine(tmp_path, Found(str(tmp_path), "mlx"), 4096, base=tmp_path)

    @asynccontextmanager
    async def order(*args: Any, **kwargs: Any) -> AsyncIterator[AsyncIterator[dict[str, Any]]]:
        async def refused() -> AsyncIterator[dict[str, Any]]:
            yield dict(event="end", why="refused", text="bad request", invalid_call=bad_call)
        yield refused()

    monkeypatch.setattr(engine, "_order", order)
    with pytest.raises(EngineError) as problem:
        async for _ in engine.answer([{"role": "user", "content": "Try"}], TOOLS, 0.7, "live"):
            pytest.fail("A refusal should not produce an answer.")
    assert isinstance(problem.value, InvalidCall) is bad_call


async def test_what_the_window_says_ends_an_earlier_doubt(
    begin: Any, stage: Stage, monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = ScriptedModel(("app_press", {"thing": "e901"}), ("app_press", {"thing": "e11"}), "Paid is on now.")
    monkeypatch.setattr(model, "is_ours", lambda _: True)
    session = await begin(model)
    session.computer.take_over(session.id, "", live=True)
    stage.play("apps", front=TEST_APP)
    ask = session.computer.hands.ask

    async def says(what: str, **given: Any) -> dict[str, Any]:
        answer = await ask(what, **given)
        if what == "press":
            things = answer["state"]["things"]
            things.append(dict(things[0], n=77, role="text", name="Applied Paid", states=[], value=None))
        return answer

    monkeypatch.setattr(session.computer.hands, "ask", says)
    await session.says("Check Paid")
    assert await session.done() == "completed"
    calls = await session.calls()
    assert calls[0].output.startswith("ERROR")
    assert calls[1].output.startswith('OK The window now says "Applied Paid".')
    assert [e["delta"] for e in session.of("content_delta")] == ["Paid is on now."]


async def test_a_wish_ends_after_four_steps_that_did_not_work(
    begin: Any, stage: Stage, monkeypatch: pytest.MonkeyPatch,
) -> None:
    steps = [("app_press", {"thing": f"e{n}"}) for n in (901, 11, 902, 24, 903, 904, 905)]
    model = ScriptedModel(*steps, "Done.")
    monkeypatch.setattr(model, "is_ours", lambda _: True)
    session = await begin(model)
    session.computer.take_over(session.id, "", live=True)
    stage.play("apps", front=TEST_APP)
    await session.says("Go back one step")
    assert await session.done() == "completed"
    assert len(await session.calls()) == len(model.requests) == 6
    assert [e["delta"] for e in session.of("content_delta")] == [words.UNCONFIRMED]
    assert not session.computer.desk(session.id).missed


async def test_a_proved_field_cannot_confirm_that_a_file_was_sent(
    begin: Any, stage: Stage, monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = ScriptedModel(("app_do", {
        "steps": [{"do": "write", "thing": "e6", "text": "Jo"}],
        "then": {"thing": "e6", "value": "Jo", "say": "The name is Jo and the file was sent."},
    }))
    monkeypatch.setattr(model, "is_ours", lambda _: True)
    session = await begin(model)
    session.computer.take_over(session.id, "", live=True)
    stage.play("apps", front=TEST_APP)
    await session.says("Change the name to Jo and send the file")
    assert await session.done() == "completed"
    assert len(model.requests) == 1 and not stage.did("sent")
    assert session.of("turn_completed")[-1]["message"]["content"] == "Name is now Jo."


def test_a_local_confirmation_does_not_add_unspoken_data() -> None:
    assert "invoice" not in words.observed("invoice", "30", "The total changed.")
    assert "app_do" not in words.observed("app_do", None, "app_do appeared.")
