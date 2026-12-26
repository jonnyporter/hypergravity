"""The end of a run and the next step in the terminal agree with the session."""

import io

from hypergravity_server.hyg.commands import _print_session_row
from hypergravity_server.hyg.follow import proof_of
from hypergravity_server.hyg.screen import Screen
from hypergravity_server.hyg.words import ending_of


def test_completed_run_with_an_old_plan_is_not_a_stop() -> None:
    plan = [{"status": "completed"}, {"status": "in_progress"}]
    session = {"plan_steps": plan, "last_run": {"outcome": "completed"}}
    assert ending_of(session) == ("Done", True)
    session["last_run"] = {"outcome": "stopped"}
    assert ending_of(session) == ("Stopped by you, 1 of 2 steps left", False)


def test_a_question_before_the_answer_command_keeps_its_punctuation() -> None:
    out = io.StringIO()
    screen = Screen(out=out, err=out)
    work = {
        "state": "needs_you", "why": "question", "line": "Which colour?",
        "next": {"do": "answer", "title": "Answer"},
    }
    session = {
        "id": "abcd", "title": "Choose", "workspace_path": "/garden", "work": work,
        "updated_at": "2026-12-26T10:00:00Z",
    }
    _print_session_row(screen, session, 40)
    expected = "Which colour? Answer: hyg watch"
    assert expected in out.getvalue()
    assert expected in proof_of(screen, work)
