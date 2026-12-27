"""Tests for `hyg agreed` and `hyg review` commands and help text."""

from __future__ import annotations

import asyncio
import io
import json
from typing import Any

import pytest
from websockets.exceptions import ConnectionClosed

from hypergravity_server.hyg import words as hyg_words
from hypergravity_server.hyg import work
from hypergravity_server.hyg.__main__ import HELP, read
from hypergravity_server.hyg.commands import Desk
from hypergravity_server.hyg.mac import HygProblem
from hypergravity_server.hyg.screen import Screen

SESSION = {
    "id": "abcd1234",
    "title": "Fix importer dates",
    "workspace_path": "/work/harbor",
    "copy_of": None,
    "updated_at": "2026-12-25T17:40:00Z",
}


class _FakeLive:
    def __init__(self, events: list[dict[str, Any] | Exception] | None = None, *, wait_forever: bool = False) -> None:
        self._events = list(events or ())
        self._wait_forever = wait_forever
        self.closed = False

    async def __aenter__(self) -> _FakeLive:
        return self

    async def __aexit__(self, *_: object) -> None:
        self.closed = True

    async def recv(self) -> str:
        if self._events:
            item = self._events.pop(0)
            if isinstance(item, Exception):
                raise item
            return json.dumps(item)
        if self._wait_forever:
            await asyncio.sleep(60)
        raise AssertionError("No more fake WebSocket events")


class _FakeMac:
    def __init__(
        self,
        *,
        responses: dict[tuple[str, str], Any] | None = None,
        live_events: list[dict[str, Any] | Exception] | None = None,
        wait_forever: bool = False,
        session: dict[str, Any] | None = None,
    ) -> None:
        self.responses = dict(responses or ())
        self.live_events = live_events
        self.wait_forever = wait_forever
        self.session = session or SESSION
        self.calls: list[tuple[str, str, Any]] = []

    def live(self, session_id: str) -> _FakeLive:
        self.calls.append(("WS", f"/ws/sessions/{session_id}", None))
        return _FakeLive(self.live_events, wait_forever=self.wait_forever)

    async def get(self, path: str, **more: Any) -> Any:
        if path == "/api/sessions" and ("GET", path) not in self.responses:
            self.calls.append(("GET", path, more.get("params")))
            return {"sessions": [self.session]}
        return self._answer("GET", path, more.get("params"))

    async def post(self, path: str, body: dict[str, Any] | None = None, **_: Any) -> Any:
        return self._answer("POST", path, body)

    async def patch(self, path: str, body: dict[str, Any]) -> Any:
        return self._answer("PATCH", path, body)

    async def delete(self, path: str) -> Any:
        return self._answer("DELETE", path, None)

    def _answer(self, method: str, path: str, payload: Any) -> Any:
        self.calls.append((method, path, payload))
        value = self.responses[(method, path)]
        if callable(value):
            return value(payload)
        if isinstance(value, Exception):
            raise value
        return value


class _FakeKeyboard:
    def __init__(self, keys: list[str]) -> None:
        self._keys = list(keys)

    async def key(self, allowed: str) -> str:
        return self._keys.pop(0) if self._keys else "n"


def _desk(mac: _FakeMac, *argv: str, keyboard: _FakeKeyboard | None = None) -> tuple[Desk, io.StringIO, io.StringIO]:
    out, err = io.StringIO(), io.StringIO()
    _, args, _ = read(list(argv))
    return Desk(mac, Screen(out=out, err=err), keyboard, args), out, err  # type: ignore[arg-type]


def test_help_and_argument_parsing() -> None:
    assert "hyg agreed" in HELP
    assert "--goal" in HELP and "--decision" in HELP and "--boundary" in HELP
    assert "replace whole list" in HELP
    assert "--clear-failed" in HELP and "--revision" in HELP
    assert "hyg review" in HELP and "--run" in HELP
    for line in HELP.splitlines():
        assert len(line) <= 80, line

    name, args, command = read([
        "agreed", "abcd", "--goal", "Keep dates",
        "--decision", "Use ISO-8601", "--decision", "Do not drop empty rows",
        "--boundary", "Keep tests unchanged", "--clear-failed", "ft1",
        "--revision", "2", "--json",
    ])
    assert name == "agreed" and command is work.agreed
    assert args.session == ["abcd"]
    assert args.goal == "Keep dates"
    assert args.decisions == ["Use ISO-8601", "Do not drop empty rows"]
    assert args.boundaries == ["Keep tests unchanged"]
    assert args.clear_failed == "ft1"
    assert args.revision == 2
    assert args.json is True

    rev_name, rev_args, rev_cmd = read(["review", "abcd", "--run", "--json"])
    assert rev_name == "review" and rev_cmd is work.review
    assert rev_args.session == ["abcd"] and rev_args.run is True and rev_args.json is True

    for bad in (
        ["agreed", "--revision", "-1", "--goal", "Bad"],
        ["agreed", "--revision", "2"],
        ["agreed", "--clear-failed", "  "],
    ):
        with pytest.raises(HygProblem):
            read(bad)


async def test_agreed_show_and_empty_and_json() -> None:
    url = "/api/sessions/abcd1234/agreed"
    empty_mac = _FakeMac(responses={("GET", url): {"revision": 1}})
    desk, out, _ = _desk(empty_mac, "agreed", "abcd")
    assert await work.agreed(desk) == 0
    assert hyg_words.AGREED_NO_GOAL in out.getvalue()
    assert "revision 1" in out.getvalue()
    assert all(method != "PATCH" for method, _, _ in empty_mac.calls)

    payload = {
        "goal": "Keep dates\x1b[31m before 1970",
        "decisions": ["Use ISO-8601\u202e"],
        "boundaries": ["Keep existing tests unchanged"],
        "checks": ["pytest"],
        "revision": 3,
        "updated_at": "2026-12-25T17:40:02Z",
        "failed_tries": [
            {
                "id": "ft1",
                "at": "2026-12-25T17:38:10Z",
                "agent_id": "codex",
                "summary": "Changed parser to int timestamps",
                "reason": "2 of 34 checks failed",
                "files": ["importer.py"],
                "kind": "check",
            }
        ],
    }
    show_mac = _FakeMac(responses={("GET", url): payload})
    desk, out, _ = _desk(show_mac, "agreed", "abcd")
    assert await work.agreed(desk) == 0
    text = out.getvalue()
    assert "Keep dates\\u001b[31m before 1970" in text
    assert "\x1b" not in text and "\u202e" not in text
    assert "Use ISO-8601\\u202e" in text
    assert "Keep existing tests unchanged" in text
    assert "pytest" in text
    assert "revision 3" in text
    assert "ft1" in text and "Changed parser to int timestamps" in text
    assert "importer.py" in text

    json_mac = _FakeMac(responses={("GET", url): payload})
    desk, out, err = _desk(json_mac, "agreed", "abcd", "--json")
    assert await work.agreed(desk) == 0
    assert json.loads(out.getvalue()) == payload
    assert err.getvalue() == ""


async def test_agreed_fetches_revision_before_patch_and_honors_explicit_revision() -> None:
    url = "/api/sessions/abcd1234/agreed"
    updated = {
        "goal": "Keep dates before 1970",
        "decisions": ["Use ISO-8601", "Fail loudly"],
        "boundaries": ["Keep tests"],
        "checks": ["pytest"],
        "revision": 5,
        "updated_at": "2026-12-25T17:41:00Z",
        "failed_tries": [],
    }

    # Without --revision, GET runs before PATCH and supplies the current revision.
    auto_mac = _FakeMac(
        responses={
            ("GET", url): {"goal": "Old", "revision": 4, "decisions": [], "boundaries": [], "checks": [], "failed_tries": []},
            ("PATCH", url): updated,
        }
    )
    desk, out, err = _desk(
        auto_mac, "agreed", "abcd",
        "--goal", "Keep dates before 1970",
        "--decision", "Use ISO-8601",
        "--decision", "Fail loudly",
        "--boundary", "Keep tests",
        "--clear-failed", " ft1 ",
        "--json",
    )
    assert await work.agreed(desk) == 0
    assert [(m, p) for m, p, _ in auto_mac.calls] == [
        ("GET", "/api/sessions"),
        ("GET", url),
        ("PATCH", url),
    ]
    assert auto_mac.calls[-1][2] == {
        "revision": 4,
        "goal": "Keep dates before 1970",
        "decisions": ["Use ISO-8601", "Fail loudly"],
        "boundaries": ["Keep tests"],
        "clear_failed_try_id": "ft1",
    }
    assert json.loads(out.getvalue()) == updated
    assert err.getvalue() == ""

    # Replacing existing decisions or boundaries without --revision prints dropped items non-interactively.
    existing = {
        "goal": "Keep dates",
        "decisions": ["Use ISO-8601", "Do not drop empty rows"],
        "boundaries": ["Keep existing tests unchanged"],
        "checks": [],
        "revision": 2,
    }
    replace_mac = _FakeMac(
        responses={
            ("GET", url): existing,
            ("PATCH", url): {**existing, "decisions": ["Fail loudly"], "boundaries": ["No new deps"], "revision": 3},
        }
    )
    desk, _, replace_err = _desk(replace_mac, "agreed", "abcd", "--decision", "Fail loudly", "--boundary", "No new deps")
    assert await work.agreed(desk) == 0
    err_text = replace_err.getvalue()
    assert "Replaces existing decisions. Dropped:" in err_text
    assert "Use ISO-8601" in err_text and "Do not drop empty rows" in err_text
    assert "Replaces existing boundaries. Dropped:" in err_text
    assert "Keep existing tests unchanged" in err_text

    # In a terminal, declining confirmation aborts before PATCH; accepting proceeds.
    decline_mac = _FakeMac(responses={("GET", url): existing})
    desk, _, decline_err = _desk(decline_mac, "agreed", "abcd", "--decision", "Fail loudly", keyboard=_FakeKeyboard(["n"]))
    assert await work.agreed(desk) == 1
    assert "Use ISO-8601" in decline_err.getvalue()
    assert all(method != "PATCH" for method, _, _ in decline_mac.calls)

    accept_mac = _FakeMac(
        responses={
            ("GET", url): existing,
            ("PATCH", url): {**existing, "decisions": ["Fail loudly"], "revision": 3},
        }
    )
    desk, _, accept_err = _desk(accept_mac, "agreed", "abcd", "--decision", "Fail loudly", keyboard=_FakeKeyboard(["y"]))
    assert await work.agreed(desk) == 0
    assert accept_err.getvalue().count("Replaces existing decisions. Dropped:") == 1
    assert any(method == "PATCH" for method, _, _ in accept_mac.calls)

    # Keeping every existing item prints no warning and does not prompt.
    keep_mac = _FakeMac(
        responses={
            ("GET", url): existing,
            ("PATCH", url): {**existing, "decisions": ["Use ISO-8601", "Do not drop empty rows", "Fail loudly"], "revision": 3},
        }
    )
    desk, _, keep_err = _desk(
        keep_mac, "agreed", "abcd",
        "--decision", "Use ISO-8601", "--decision", "Do not drop empty rows", "--decision", "Fail loudly",
        keyboard=_FakeKeyboard([]),
    )
    assert await work.agreed(desk) == 0
    assert "Dropped:" not in keep_err.getvalue()

    # With --revision N, PATCH sends N directly without fetching GET first.
    script_mac = _FakeMac(responses={("PATCH", url): updated})
    desk, out, _ = _desk(script_mac, "agreed", "abcd", "--revision", "4", "--goal", "")
    assert await work.agreed(desk) == 0
    assert [(m, p) for m, p, _ in script_mac.calls] == [
        ("GET", "/api/sessions"),
        ("PATCH", url),
    ]
    assert script_mac.calls[-1][2] == {"revision": 4, "goal": ""}
    assert "Keep dates before 1970" in out.getvalue()

    # Conflict error from helper bubbles up cleanly as HygProblem.
    conflict_mac = _FakeMac(
        responses={("PATCH", url): HygProblem("Agreed state changed elsewhere. Reload before saving.")}
    )
    desk, _, _ = _desk(conflict_mac, "agreed", "abcd", "--revision", "2", "--goal", "Stale")
    with pytest.raises(HygProblem, match="Agreed state changed elsewhere"):
        await work.agreed(desk)

    # Older helper omitting revision fails with update message instead of sending PATCH.
    old_mac = _FakeMac(responses={("GET", url): {"goal": "Old"}})
    desk, _, _ = _desk(old_mac, "agreed", "abcd", "--goal", "New")
    with pytest.raises(HygProblem, match=hyg_words.AGREED_OLD_HELPER):
        await work.agreed(desk)
    assert all(method != "PATCH" for method, _, _ in old_mac.calls)

    bool_mac = _FakeMac(responses={("GET", url): {"goal": "Old", "revision": True}})
    desk, _, _ = _desk(bool_mac, "agreed", "abcd", "--goal", "New")
    with pytest.raises(HygProblem, match=hyg_words.AGREED_OLD_HELPER):
        await work.agreed(desk)


async def test_review_prints_findings_read_first_notes_and_exit_codes() -> None:
    changes_url = "/api/sessions/abcd1234/changes"
    clear_finding = {
        "id": "g1",
        "path": "auth.test.ts",
        "name": "test_valid_date",
        "kind": "always_true",
        "clear": True,
        "before_line": 42,
        "after_line": 42,
        "fact": "The new check can pass independently of the result.",
        "before": "expect(valid).toBe(true)",
        "after": "expect(true).toBe(true)\x1b[31m\u2028+ fake_line\roverwritten",
    }
    warn_finding = {
        "id": "g2",
        "path": "date.test.ts",
        "name": "test_parse",
        "kind": "renamed",
        "clear": False,
        "before_line": 10,
        "after_line": 12,
        "fact": "Test name changed.",
    }
    read_first = {
        "total": 420,
        "places": [
            {"path": "importer.py", "first": 80, "last": 92, "reason": "Untested branch", "side": "head"},
            {"path": "old.py", "first": 5, "last": 5, "reason": "Removed guard", "side": "base"},
        ],
        "folded": [
            {"path": "parse.py", "lines": 18, "why": "moved", "detail": ""},
            {"path": "parse.py", "lines": 2, "why": "only white space", "detail": ""},
        ],
        "touches": [
            {"kind": "package", "path": "package.json", "line": 12, "detail": "2 new packages", "callers": ["app.ts"]},
            {"kind": "auth", "path": "auth.py", "line": 4, "detail": "token check", "callers": []},
        ],
    }
    review_note = {
        "state": "done",
        "agent_id": "claude",
        "tree": "9f2a1c",
        "is_stale": True,
        "summary": "Matches goal except empty dates silently return null.\u202e",
        "notes": [{"path": "importer.py", "line": 88, "kind": "gap", "text": "Empty date skips the error check."}],
    }

    # Blocked (clear == True) exits 1 and puts blocked findings before warnings.
    blocked_payload = {
        "is_git_repo": True,
        "tree": "newtree",
        "guard_findings": [warn_finding, clear_finding],
        "read_first": read_first,
        "review": review_note,
        "files": [],
    }
    seen = ("POST", "/api/sessions/abcd1234/seen")
    blocked_mac = _FakeMac(responses={("GET", changes_url): blocked_payload, seen: {}})
    desk, out, _ = _desk(blocked_mac, "review", "abcd")
    assert await work.review(desk) == 1
    text = out.getvalue()
    assert text.index("auth.test.ts:42") < text.index("date.test.ts:12")
    assert "blocks merge" in text and "warning" in text
    assert "expect(valid).toBe(true)" in text
    assert "expect(true).toBe(true)\\u001b[31m\\u2028+ fake_line\\u000doverwritten" in text
    assert sum(1 for line in text.splitlines() if line.startswith("    + ")) == 1
    assert "\x1b" not in text and "\u202e" not in text and "\u2028" not in text and "\r" not in text
    assert "420 lines" in text
    assert "packages" in text and "package.json:12" in text and "callers: app.ts" in text
    assert "sign-in" in text and "auth.py:4" in text
    assert "importer.py:80-92" in text and "old.py:5" in text and "(before)" in text
    assert "1 file folded" in text
    assert "out of date after edits" in text
    assert "Matches goal except empty dates silently return null.\\u202e" in text
    assert "importer.py:88" in text and "gap" in text and "Empty date skips the error check." in text
    assert [call for call in blocked_mac.calls if call[0] == "POST"] == [(*seen, {"tests": ["g2", "g1"]})]

    # Same payload with --json outputs only review fields and still exits 1.
    json_blocked_mac = _FakeMac(responses={("GET", changes_url): blocked_payload})
    desk, out, err = _desk(json_blocked_mac, "review", "abcd", "--json")
    assert await work.review(desk) == 1
    assert json.loads(out.getvalue()) == {
        "tree": "newtree",
        "guard_findings": [warn_finding, clear_finding],
        "read_first": read_first,
        "review": review_note,
    }
    assert err.getvalue() == ""

    assert all(method != "POST" for method, _, _ in json_blocked_mac.calls)

    # Only warning findings (clear == False) exits 0.
    unblocked_mac = _FakeMac(
        responses={seen: {}, ("GET", changes_url): {"tree": "t1", "guard_findings": [warn_finding], "read_first": read_first, "review": None}}
    )
    desk, out, _ = _desk(unblocked_mac, "review", "abcd")
    assert await work.review(desk) == 0
    assert "warning" in out.getvalue() and "blocked" not in out.getvalue()

    assert [call for call in unblocked_mac.calls if call[0] == "POST"] == [(*seen, {"tests": ["g2"]})]

    # Older helper omitting Step 3 fields prints empty message and exits 0.
    empty_mac = _FakeMac(responses={("GET", changes_url): {"is_git_repo": True, "files": []}})
    desk, out, _ = _desk(empty_mac, "review", "abcd")
    assert await work.review(desk) == 0
    assert hyg_words.REVIEW_NONE in out.getvalue()
    assert all(method != "POST" for method, _, _ in empty_mac.calls)


async def test_review_run_waits_for_event_handles_failures_cancel_and_disconnect() -> None:
    changes_url = "/api/sessions/abcd1234/changes"
    review_url = "/api/sessions/abcd1234/review"
    done_review = {
        "state": "done",
        "agent_id": "codex",
        "tree": "t1",
        "is_stale": False,
        "summary": "Matches the goal.",
        "notes": [],
    }
    stale_cancel_event = {"type": "review_updated", "review": {"state": "cancelled", "agent_id": "claude", "tree": "t0", "is_stale": True, "summary": "", "notes": []}}
    get_count = 0

    def changes_during_run(_: Any) -> dict[str, Any]:
        nonlocal get_count
        get_count += 1
        return {
            "tree": "t1",
            "guard_findings": [],
            "read_first": None,
            "review": {"state": "running", "agent_id": "codex", "tree": "t1"} if get_count == 1 else done_review,
        }

    run_mac = _FakeMac(
        responses={
            ("POST", review_url): {"state": "running", "agent_id": "codex", "tree": "t1", "is_stale": False, "summary": "", "notes": []},
            ("GET", changes_url): changes_during_run,
        },
        live_events=[
            {"type": "review_updated", "review": {"state": "running", "agent_id": "codex", "tree": "t1"}},
            stale_cancel_event,
            {"type": "review_updated", "review": done_review},
        ],
    )
    desk, out, err = _desk(run_mac, "review", "abcd", "--run")
    assert await work.review(desk) == 0
    assert [m for m, _, _ in run_mac.calls] == ["GET", "WS", "POST", "GET", "GET"]
    assert "Matches the goal." in out.getvalue()
    assert err.getvalue().startswith("Fix importer dates")

    # Failed review run exits 1.
    failed_review = {"state": "failed", "agent_id": "codex", "tree": "t1", "is_stale": False, "summary": "Timed out.", "notes": []}
    fail_mac = _FakeMac(
        responses={
            ("POST", review_url): {"state": "running", "agent_id": "codex", "tree": "t1"},
            ("GET", changes_url): {"tree": "t1", "guard_findings": [], "read_first": None, "review": failed_review},
        },
        live_events=[{"type": "review_updated", "review": failed_review}],
    )
    desk, out, _ = _desk(fail_mac, "review", "abcd", "--run")
    assert await work.review(desk) == 1
    assert "Timed out." in out.getvalue()

    # Cancelling --run sends DELETE /review.
    cancel_mac = _FakeMac(
        responses={
            ("POST", review_url): {"state": "running", "agent_id": "codex", "tree": "t1"},
            ("DELETE", review_url): {"state": "cancelled", "agent_id": "codex", "tree": "t1"},
        },
        wait_forever=True,
    )
    desk, _, _ = _desk(cancel_mac, "review", "abcd", "--run")
    task = asyncio.create_task(work.review(desk))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert ("DELETE", review_url, None) in cancel_mac.calls

    # Disconnecting mid-review raises a plain HygProblem.
    drop_mac = _FakeMac(
        responses={("POST", review_url): {"state": "running", "agent_id": "codex", "tree": "t1"}},
        live_events=[ConnectionClosed(None, None)],
    )
    desk, _, _ = _desk(drop_mac, "review", "abcd", "--run")
    with pytest.raises(HygProblem, match=hyg_words.REVIEW_LOST_CONNECTION):
        await work.review(desk)

    # Cancelled, idle, or missing review state after --run exits 1.
    for state_payload in (
        {"state": "cancelled", "agent_id": "codex", "tree": "t1", "is_stale": False, "summary": "", "notes": []},
        {"state": "idle"},
        None,
    ):
        incomplete_mac = _FakeMac(
            responses={
                ("POST", review_url): {"state": "running", "agent_id": "codex", "tree": "t1"},
                ("GET", changes_url): {"tree": "t1", "guard_findings": [], "read_first": None, "review": state_payload},
            },
            live_events=[{"type": "review_updated", "review": state_payload or {"state": "cancelled"}}],
        )
        desk, _, _ = _desk(incomplete_mac, "review", "abcd", "--run")
        assert await work.review(desk) == 1

    # Immediate non-done response from POST /review also exits 1.
    immediate_mac = _FakeMac(
        responses={
            ("POST", review_url): {"state": "cancelled", "agent_id": "codex", "tree": "t1"},
            ("GET", changes_url): {"tree": "t1", "guard_findings": [], "read_first": None, "review": {"state": "cancelled"}},
        }
    )
    desk, _, _ = _desk(immediate_mac, "review", "abcd", "--run")
    assert await work.review(desk) == 1


async def test_review_run_polls_on_silence_and_times_out(monkeypatch: pytest.MonkeyPatch) -> None:
    changes_url = "/api/sessions/abcd1234/changes"
    review_url = "/api/sessions/abcd1234/review"
    monkeypatch.setattr(work, "_REVIEW_POLL_SECONDS", 0.02)
    monkeypatch.setattr(work, "_REVIEW_WAIT_SECONDS", 0.12)

    done_review = {"state": "done", "agent_id": "codex", "tree": "t1", "is_stale": False, "summary": "Finished.", "notes": []}
    poll_mac = _FakeMac(
        responses={
            ("POST", review_url): {"state": "running", "agent_id": "codex", "tree": "t1"},
            ("GET", changes_url): {"tree": "t1", "guard_findings": [], "read_first": None, "review": done_review},
        },
        wait_forever=True,
    )
    desk, out, _ = _desk(poll_mac, "review", "abcd", "--run")
    assert await work.review(desk) == 0
    assert "Finished." in out.getvalue()

    stuck_mac = _FakeMac(
        responses={
            ("POST", review_url): {"state": "running", "agent_id": "codex", "tree": "t1"},
            ("GET", changes_url): {"tree": "t1", "guard_findings": [], "read_first": None, "review": {"state": "running"}},
        },
        wait_forever=True,
    )
    desk, _, _ = _desk(stuck_mac, "review", "abcd", "--run")
    with pytest.raises(HygProblem, match=hyg_words.REVIEW_TIMED_OUT):
        await work.review(desk)
