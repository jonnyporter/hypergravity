"""What a model of our own engines reads: it only ever grows at its end."""

from __future__ import annotations

from typing import Any

import pytest

from hypergravity_server.agent import MODE_INSTRUCTIONS
from hypergravity_server.conversation import BEGINNING, estimate, write_out
from hypergravity_server.db import utc_now
from hypergravity_server.models import ChatMessage, SessionSummary, ToolCallItem


def session(mode: str = "agent", folder: str = "/work") -> SessionSummary:
    return SessionSummary(
        id="s", title="Work", workspace_path=folder, model_id="one", agent_mode=mode,  # type: ignore[arg-type]
        created_at=utc_now(), updated_at=utc_now(),
    )


def message(role: str, content: str = "", **more: Any) -> ChatMessage:
    return ChatMessage(
        id="m", session_id="s", role=role, content=content, created_at=utc_now(), **more  # type: ignore[arg-type]
    )


def step(number: int, size: int = 40) -> ChatMessage:
    call = ToolCallItem(
        id=f"c{number}", name="read_file", arguments_json='{"path":  "a.py"}', status="completed",
        output=f"{number} " + "x" * size,
    )
    return message("assistant", reasoning_content=f"thought {number}", tool_calls=[call])


def write(history: list[ChatMessage], mode: str = "agent", room: int = 32768, **more: Any) -> list[dict[str, Any]]:
    return write_out(session(mode), history, modes=MODE_INSTRUCTIONS, room=room, **more)


def test_every_message_adds_something_and_changes_nothing() -> None:
    history: list[ChatMessage] = []
    before: list[dict[str, Any]] = []
    turns = [
        (message("user", "Plan it", agent_mode="plan"), "plan"), (step(1), "plan"),
        (message("assistant", "Here is the plan"), "plan"),
        (message("user", "Do it", agent_mode="agent"), "agent"), (step(2), "agent"),
        (message("steer", "Faster", agent_mode="agent"), "agent"), (step(3), "agent"),
        (message("assistant", "Done"), "agent"), (message("user", "Thanks", agent_mode="agent"), "agent"),
    ]
    for new, mode in turns:
        history.append(new)
        now = write(history, mode)
        assert now[: len(before)] == before
        before = now
    texts = [m["content"] for m in before if m["role"] == "user"]
    assert before[0] == {"role": "system", "content": BEGINNING}
    assert "/work" not in BEGINNING and "/work" in texts[0]
    # The mode is told where it is new, and only there.
    assert ["Mode: PLAN" in t for t in texts] == [True, False, False, False]
    assert ["Mode: AGENT" in t for t in texts] == [False, True, False, False]
    assert texts[2:] == ["[User steering update]: Faster", "Thanks"]
    assert before[2]["reasoning_content"] == "thought 1"
    assert before[2]["tool_calls"][0]["function"]["arguments"] == '{"path":  "a.py"}'


def test_a_mode_that_changes_during_the_work_is_told_at_once() -> None:
    history = [message("user", "Look", agent_mode="ask"), step(1)]
    assert "Mode: ASK" in write(history, "ask")[1]["content"]
    assert "Mode: AUTO" in write(history, "auto")[1]["content"]


def test_messages_from_before_have_no_mode() -> None:
    texts = [m["content"] for m in write([message("user", "One"), message("user", "Two")])[1:]]
    assert "Mode: AGENT" in texts[0] and texts[1] == "Two"


def test_pictures_stay_pictures() -> None:
    history = [message("user", "See", image_data_urls=["data:image/png;base64,AA"])]
    content = write(history)[1]["content"]
    assert [part["type"] for part in content] == ["text", "text", "image_url"]
    assert "Omitted 1 image(s)" in write(history, is_vision=False)[1]["content"]


def test_what_was_asked_is_never_cut_off() -> None:
    history = [message("user", "First question"), message("assistant", "Yes")]
    history += [message("user", "Rename the files " + "y" * 20_000)]
    beginnings = []
    for number in range(80):
        history.append(step(number, 2000))
        now = write(history, room=16384)
        assert estimate(now) <= 16384 - 4096
        assert any("Rename the files" in str(m["content"]) for m in now if m["role"] == "user")
        assert now[-1]["content"].startswith(f"{number} ")
        beginnings.append(str(now[:3]))
    assert len(set(beginnings)) <= 14
    assert "were left out to save room" in now[1]["content"] and len(now[1]["content"]) < 7000
    assert not any("First question" in str(m["content"]) for m in now)


def test_old_thoughts_go_first_when_room_is_short() -> None:
    history = [message("user", "One"), *(step(n) for n in range(5)), message("user", "Two"), step(9)]
    for old in history[1:6]:
        old.reasoning_content = "t" * 6000
    now = write(history, room=8192)
    assert [("reasoning_content" in m) for m in now if m["role"] == "assistant"] == [False] * 5 + [True]
    assert "One" in now[1]["content"]


@pytest.mark.parametrize("stretch", [1.0, 2.0])
def test_real_tokens_count(stretch: float) -> None:
    history = [message("user", f"{n} " + "word " * 300) for n in range(100)]
    assert estimate(write(history, room=16384, stretch=stretch)) <= (16384 - 4096) / stretch + 100
