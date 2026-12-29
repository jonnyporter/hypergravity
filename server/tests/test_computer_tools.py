"""What models ask for in other apps, however they write it, and what a session without apps never sees."""

from __future__ import annotations

import re
from typing import Any

import pytest

from hypergravity_server.computer.tools import (
    COMPUTER_TOOLS, DEFINITIONS, LIVE, LOCAL_LIVE, PROMPT, STEPS, TAKES_OVER, WAY_IN, checked, definitions, number_of,
)
from hypergravity_server.tools import ALL_TOOLS, TOOL_DEFINITIONS, validate_tool_arguments


@pytest.mark.parametrize(
    ("written", "number"),
    [
        (20, 20), (20.0, 20), ("20", 20), ("e20", 20), ("E20", 20), ("[e20]", 20), (" e20 ", 20), ('e20 button "Send"', 20),
        ("button e20", 20), ("the Send button (e20)", 20),
        (0, None), (-3, None), ("", None), ("Send", None), (True, None), (None, None), ([10, 20], None), ({"n": 20}, None),
        ("e", None), ("2041st", None),
    ],
)  # fmt: skip
def test_a_number_in_every_form(written: Any, number: int | None) -> None:
    assert number_of(written) == number


@pytest.mark.parametrize(
    ("tool", "given", "meant"),
    [
        ("list_apps", {}, {}),
        ("list_apps", {"search": "Mail", "why": "because"}, {"search": "Mail"}),
        ("app_open", {"app": "Google Chrome"}, {"app": "Google Chrome"}),
        ("app_open", {"app": "Google Chrome", "url": " https://example.com/a "}, {"app": "Google Chrome", "url": "https://example.com/a"}),
        ("app_open", {"app": "Preview", "file": "report.pdf"}, {"app": "Preview", "file": "report.pdf"}),
        ("app_look", {"app": "Mail", "window": None, "thing": ""}, {"app": "Mail"}),
        ("app_look", {"window": "window 2", "search": 12}, {"window": 2, "search": "12"}),
        ("app_look", {"thing": "20"}, {"thing": "e20"}),
        ("app_press", {"thing": "e20"}, {"thing": "e20"}),
        ("app_press", {"thing": 20, "times": "2"}, {"thing": "e20", "times": 2}),
        ("app_press", {"thing": 20, "times": 7}, {"thing": "e20", "times": 2}),
        ("app_press", {"x": "10", "y": 20.4}, {"at": [10, 20]}),
        ("app_press", {"thing": 20, "stakes": "sends"}, {"thing": "e20", "stakes": "sends"}),
        ("app_press", {"thing": 20, "stakes": "none"}, {"thing": "e20"}),
        ("app_write", {"thing": 6, "text": "Jane"}, {"thing": "e6", "text": "Jane"}),
        ("app_write", {"thing": 6, "text": 125.5}, {"thing": "e6", "text": "125.5"}),
        ("app_write", {"thing": 6, "text": ""}, {"thing": "e6", "text": ""}),
        ("app_write", {"thing": 6, "text": "more", "append": "true"}, {"thing": "e6", "text": "more", "append": True}),
        ("app_write", {"thing": 6, "text": "more", "append": "false"}, {"thing": "e6", "text": "more"}),
        ("app_write", {"text": "42", "append": True}, {"text": "42"}),
        ("app_choose", {"menu": ["File", "Export", "PDF…"]}, {"menu": ["File", "Export", "PDF…"]}),
        ("app_choose", {"menu": '["File", "Save…"]'}, {"menu": ["File", "Save…"]}),
        ("app_choose", {"menu": "File > Export > PDF"}, {"menu": ["File", "Export", "PDF"]}),
        ("app_choose", {"menu": "File → Save"}, {"menu": ["File", "Save"]}),
        ("app_choose", {"menu": "File/Save"}, {"menu": ["File", "Save"]}),
        ("app_choose", {"menu": "View > Show/Hide"}, {"menu": ["View", "Show/Hide"]}),
        ("app_choose", {"thing": 7, "option": "Food"}, {"thing": "e7", "option": "Food"}),
        ("app_choose", {"thing": 7}, {"thing": "e7"}),
        ("app_scroll", {"to": "Down"}, {"to": "down"}),
        ("app_scroll", {"to": "e40", "pages": "3"}, {"to": "e40", "pages": 3}),
        ("app_keys", {"keys": "cmd+s"}, {"keys": "cmd+s"}),
        ("app_keys", {"keys": "return", "thing": 6}, {"keys": "return", "thing": "e6"}),
        ("app_drag", {"thing": 12, "to": "e30"}, {"thing": "e12", "to": "e30"}),
        ("app_drag", {"x": 1, "y": 2, "to_x": 3, "to_y": 4}, {"at": [1, 2], "to": [3, 4]}),
        ("app_wait", {"text": "Done"}, {"text": "Done", "seconds": 30}),
        ("app_wait", {"thing": 25, "gone": True, "seconds": 500}, {"thing": "e25", "gone": True, "seconds": 120}),
        ("app_script", {"text": "return 1"}, {"text": "return 1"}),
        ("app_picture", {}, {}),
        ("hand_over", {"what": "Type the code."}, {"what": "Type the code."}),
        ("work_list", {}, {}),
        ("work_list", {"items": ["a", " b ", ""]}, {"items": ["a", "b"]}),
        ("work_list", {"items": "- a\n- b"}, {"items": ["a", "b"]}),
        ("work_list", {"items": '["a", "b"]'}, {"items": ["a", "b"]}),
        ("work_list", {"item": "2", "state": "Skipped", "note": "No date"}, {"item": 2, "state": "skipped", "note": "No date"}),
        ("work_list", {"item": 2}, {"item": 2, "state": "done"}),
    ],
)  # fmt: skip
def test_what_is_meant(tool: str, given: dict[str, Any], meant: dict[str, Any]) -> None:
    assert checked(tool, given) == meant


@pytest.mark.parametrize(
    ("tool", "given", "hint"),
    [
        ("app_press", {}, "such as e20"),
        ("app_press", {"thing": "Send"}, "a number from the last look"),
        ("app_press", {"x": 10}, "such as e20"),
        ("app_press", {"x": "left", "y": 1}, "'x' must be a number"),
        ("app_write", {}, "the field to write into"),
        ("app_choose", {}, "needs 'menu'"),
        ("app_choose", {"menu": ["File"]}, "the menu and the command"),
        ("app_choose", {"menu": "File"}, "the menu and the command"),
        ("app_scroll", {}, "up, down, left"),
        ("app_scroll", {"to": "there"}, "a number from the last look"),
        ("app_keys", {}, "cmd+s"),
        ("app_drag", {"thing": 1}, "where to drop it"),
        ("app_drag", {"thing": 1, "to": [10, 20]}, "a number from the last look"),
        ("app_drag", {"to": 1}, "what to drag"),
        ("app_wait", {}, "'text' or 'thing'"),
        ("app_look", {"window": "the first"}, "number of a window"),
        ("app_open", {}, "app_open needs 'app'"),
        ("app_open", {"app": "Safari", "file": "a.html", "url": "https://example.com"}, "not both"),
        ("app_open", {"app": "Safari", "url": "javascript:alert(1)"}, "http:// or https://"),
        ("app_open", {"app": "Safari", "url": "file:///etc/passwd"}, "http:// or https://"),
        ("app_script", {}, "the whole script"),
        ("hand_over", {}, "what the person should do"),
        ("work_list", {"item": 1, "state": "maybe"}, "done, skipped or failed"),
        ("app_fly", {}, "Unknown tool"),
        ("app_press", ["e20"], "JSON object"),
    ],
)
def test_a_mistake_comes_back_with_a_hint(tool: str, given: Any, hint: str) -> None:
    with pytest.raises(ValueError, match=re.escape(hint)):
        checked(tool, given)


def test_the_tools_are_whole() -> None:
    names = [tool["function"]["name"] for tool in DEFINITIONS]
    assert len(set(names)) == len(names) == len(COMPUTER_TOOLS) and set(STEPS) < COMPUTER_TOOLS
    assert not COMPUTER_TOOLS & ALL_TOOLS
    for tool in DEFINITIONS:
        given = tool["function"]["parameters"]
        assert set(given["required"]) <= set(given["properties"]), tool["function"]["name"]
        assert all("description" in one or "enum" in one for one in given["properties"].values())
    # Without eyes there is nothing to do with a picture.
    assert [tool["function"]["name"] for tool in definitions(can_see=False)] == [name for name in names if name != "app_picture"]
    # Everything a small model has to read once it works in an app, in about 2,400 tokens. Before, it is a fifth of that.
    assert len(PROMPT) + len(str(DEFINITIONS)) < 10_400
    assert len(str(WAY_IN)) < 2_200 and [tool["function"]["name"] for tool in WAY_IN] == ["list_apps", "app_open", "app_look"]
    for guidance in (LIVE, LOCAL_LIVE, TAKES_OVER):
        assert "app_open" in guidance and "app_picture" in guidance and "cmd+l" in guidance


def test_the_other_tools_are_checked_as_before() -> None:
    assert validate_tool_arguments("app_press", {"x": 1, "y": 2}) == {"x": 1, "y": 2}
    with pytest.raises(ValueError, match="such as e20"):
        validate_tool_arguments("app_press", {})
    assert not COMPUTER_TOOLS & {tool["function"]["name"] for tool in TOOL_DEFINITIONS}


@pytest.mark.parametrize("stake", ["changes!CH_se!tting", "sends!", ["buys"]])
def test_an_unreadable_warning_is_never_silently_dropped(stake: object) -> None:
    with pytest.raises(ValueError, match="stakes"):
        checked("app_press", {"thing": 24, "stakes": stake})
    with pytest.raises(ValueError, match="stakes"):
        checked("app_do", {"steps": [{"do": "press", "name": "Blue", "stakes": stake}]})


def test_a_warning_in_a_plan_applies_to_writing_and_dragging_too() -> None:
    plan = checked("app_do", {"steps": [
        {"do": "write", "thing": "e1", "text": "yes", "stakes": "sends"},
        {"do": "drag", "thing": "e2", "to": "e3", "stakes": "deletes"},
    ]})
    assert [step["given"]["stakes"] for step in plan["steps"]] == ["sends", "deletes"]


def test_a_space_in_a_key_cannot_turn_a_targeted_write_into_typing_at_the_cursor() -> None:
    step = {"do": "write", " thing": "e20", "text": "210"}
    with pytest.raises(ValueError, match="thing"):
        checked("app_do", {"steps": [step]})
    with pytest.raises(ValueError, match="stakes"):
        checked("app_press", {"thing": "e20", "stakes ": "publishes"})
