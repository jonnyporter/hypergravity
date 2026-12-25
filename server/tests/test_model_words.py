"""The texts about models: right at the edges, and not longer than there is room for."""

from __future__ import annotations

import pytest

from hypergravity_server.localmodels import words

LONGEST = "Qwen3.6 35B A3B Instruct 4-bit"


@pytest.mark.parametrize(("minutes", "line"), [
    (0.2, "Less than 1 minute left"),
    (0.8, "1 minute left"),
    (1.6, "2 minutes left"),
    (59.4, "59 minutes left"),
    (59.6, "1 hour left"),
    (61, "1 hour 1 minute left"),
    (119.4, "1 hour 59 minutes left"),
    (119.6, "2 hours left"),
    (599, "9 hours 59 minutes left"),
    (599.6, "10 hours left"),
    (1800, "30 hours left"),
])
def test_the_time_that_is_left_never_jumps(minutes: float, line: str) -> None:
    assert words.time_left(minutes * 60) == line and len(line) <= 24


def test_a_technical_reason_is_marked_as_one() -> None:
    for line in (words.model_refused, lambda reason: words.not_loaded_by_lm_studio("One", reason)):
        plain = line("")
        assert plain == line("  ") and plain.endswith(".")
        assert line("bad shape").startswith(plain) and line("bad shape").endswith(" reported: “bad shape.”")
        assert line("It broke.").endswith(" reported: “It broke.”")


def test_no_text_is_too_long() -> None:
    trash = words.ask_trash_shared(LONGEST, "LM Studio", 21.2e9, 0.6e9)
    assert LONGEST in trash and "LM Studio" in trash and "21.8 GB" in trash
    for longest, texts in {
        160: [trash, *(words.conversation_too_long(131072, longer) for longer in (True, False))],
        100: [words.model_refused(""), words.not_loaded_by_lm_studio(LONGEST, "")],
        70: [words.HELPER_THERE, words.HELPER_NONE],
    }.items():
        assert not [text for text in texts if len(text) > longest]
