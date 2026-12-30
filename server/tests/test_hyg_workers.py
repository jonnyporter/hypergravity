"""Tests for `hyg workers`, `hyg race`, `hyg split`, `hyg land --group`, `hyg go --clean`, and group nesting."""

from __future__ import annotations

import asyncio
import io
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from hyg_review import run_review, with_preview

from support.rights import is_private
from hypergravity_server.hyg.confirm import NotConfirmed
from hypergravity_server.hyg import __main__ as hyg_main
from hypergravity_server.hyg import commands, follow, workers
from hypergravity_server.hyg import words as hyg_words
from hypergravity_server.hyg.__main__ import HELP, read
from hypergravity_server.hyg.commands import Desk
from hypergravity_server.hyg.mac import HygProblem, Mac
from hypergravity_server.hyg.screen import Screen


class _FakeKeyboard:
    def __init__(self, keys: list[str] | None = None) -> None:
        self._keys = list(keys or ())
        self.allowed_history: list[str] = []

    async def key(self, allowed: str, *, wait: float | None = None) -> str:
        del wait
        self.allowed_history.append(allowed)
        if not self._keys:
            raise EOFError
        pressed = self._keys.pop(0)
        assert pressed in allowed, f"{pressed!r} not in {allowed!r}"
        return pressed

    async def line(self, *, or_empty: bool = False) -> str:
        del or_empty
        raise EOFError


def _run_cli(
    handler: Any,
    argv: list[str],
    *,
    keyboard: _FakeKeyboard | None = None,
) -> tuple[int, str, str]:
    _, args, action = read(argv)
    out, err = io.StringIO(), io.StringIO()
    screen = Screen(out=out, err=err)

    async def go() -> int:
        client = httpx.AsyncClient(
            base_url="http://127.0.0.1", transport=httpx.MockTransport(with_preview(handler))
        )
        async with Mac("http://127.0.0.1", "tok", client=client) as mac:
            desk = Desk(mac, screen, keyboard, args)  # type: ignore[arg-type]
            return await run_review(action(desk), err)  # type: ignore[arg-type]

    code = asyncio.run(go())
    return code, out.getvalue(), err.getvalue()


def _future_ts(hours: int) -> float:
    return (datetime.now(UTC) + timedelta(hours=hours)).timestamp()


def _sample_workers() -> dict[str, Any]:
    soon = _future_ts(2)
    later = _future_ts(48)
    return {
        "agents": [
            {
                "id": "claude",
                "name": "Claude Code",
                "state": "ready",
                "plan": "Max",
                "usage": [
                    {"name": "5 hours", "used": 0.92, "resets_at": soon},
                    {"name": "Week", "used": 0.60, "resets_at": later},
                ],
                "outlook": {
                    "left": 0.40,
                    "resets_at": later,
                    "to_come": 0.714,
                    "used_up_until": None,
                    "runs_out_at": _future_ts(24),
                    "seen_at": soon - 7200,
                },
                "record": {
                    "sessions": 14,
                    "landed": 12,
                    "median_minutes": 14,
                    "median_rounds": 2,
                    "undone": 1,
                },
                "cost": {
                    "tokens_in": 1_200_000,
                    "tokens_cached": 1_008_000,
                    "tokens_out": 84_000,
                    "estimated_usd": 14.2,
                    "is_estimate": True,
                    "by_day": [{"day": "2026-12-25", "tokens_in": 180_000, "estimated_usd": 2.1}],
                },
            },
            {
                "id": "codex",
                "name": "Codex",
                "state": "ready",
                "plan": "Pro 100",
                "usage": [{"name": "Week", "used": 0.29, "resets_at": later}],
                "outlook": {
                    "left": 0.71,
                    "resets_at": later,
                    "to_come": 0.50,
                    "used_up_until": None,
                    "runs_out_at": None,
                    "seen_at": soon - 7200,
                },
                "record": {
                    "sessions": 10,
                    "landed": 9,
                    "median_minutes": 11,
                    "median_rounds": 1,
                    "undone": 0,
                },
                "cost": {
                    "tokens_in": 680_000,
                    "tokens_cached": 516_800,
                    "tokens_out": 40_000,
                    "estimated_usd": 6.8,
                    "is_estimate": True,
                    "by_day": [{"day": "2026-12-25", "tokens_in": 80_000, "estimated_usd": 0.8}],
                },
            },
            {
                "id": "antigravity",
                "name": "Antigravity",
                "state": "signed_out",
                "plan": None,
                "usage": [],
                "outlook": None,
                "record": None,
                "cost": None,
            },
            {
                "id": "local",
                "name": "Qwen3 14B",
                "state": "ready",
                "plan": None,
                "usage": [],
                "outlook": None,
                "record": None,
                "cost": {
                    "tokens_in": 420_000,
                    "tokens_cached": 0,
                    "tokens_out": 20_000,
                    "estimated_usd": 0.0,
                    "is_estimate": True,
                    "by_day": [{"day": "2026-12-25", "tokens_in": 420_000, "estimated_usd": 0.0}],
                },
            },
        ],
        "advice": {
            "worker": "local",
            "others": ["codex", "claude"],
            "because": "saving",
            "plan": "claude",
            "until": soon,
            "line": "Suggesting Qwen3 14B for small fixes while Claude Code catches up",
        },
        "settings": {
            "hand_over_auto": False,
            "suggest_local_when_low": True,
            "fallback_order": ["codex", "antigravity", "local"],
            "guards": {"same_error_limit": 4},
        },
    }


def _sample_race(*, kept: str | None = None, rec: str | None = "s-codex-1", removed: bool = False) -> dict[str, Any]:
    return {
        "id": "race-9f1c",
        "project": "/work/harbor-api",
        "base_commit": "a1b2c3d4e5f6",
        "kept_session_id": kept,
        "recommended_session_id": rec,
        "why_recommended": "Passed all 34 checks with fewer changed lines.",
        "loser_removed": removed,
        "entries": [
            {
                "session_id": "s-codex-1",
                "agent_id": "codex",
                "model_id": "default",
                "checks_passed": 34,
                "checks_failed": 0,
                "added": 48,
                "removed": 12,
                "files": 3,
                "seconds": 250.0,
                "estimated_usd": 0.42,
                "limit_share": 0.03,
                "copy_removed": False,
            },
            {
                "session_id": "s-claude-2",
                "agent_id": "claude",
                "model_id": "default",
                "checks_passed": 32,
                "checks_failed": 2,
                "added": 91,
                "removed": 20,
                "files": 5,
                "seconds": 362.0,
                "estimated_usd": 0.88,
                "limit_share": 0.06,
                "copy_removed": removed,
            },
        ],
    }


def _sample_group(state: str = "draft", *, error: str | None = None) -> dict[str, Any]:
    return {
        "id": "grp-4a2b",
        "project": "/work/harbor-api",
        "title": "Search rewrite",
        "target": "main",
        "integration_branch": "hyg/group-4a2b",
        "state": state,
        "line": "Draft, 2 parts" if state == "draft" else "1 working, 1 waiting for Parse input",
        "error": error,
        "parts": [
            {
                "id": "p1",
                "session_id": "s1" if state != "draft" else None,
                "title": "Parse input",
                "prompt": "Parse search queries",
                "agent_id": "codex",
                "model_id": "default",
                "touches": ["parser.py"],
                "after": [],
                "stage": "draft" if state == "draft" else "working",
                "clash_with": [],
            },
            {
                "id": "p2",
                "session_id": "s2" if state != "draft" else None,
                "title": "Index tokens",
                "prompt": "Update index builder",
                "agent_id": "claude",
                "model_id": "default",
                "touches": ["parser.py", "index.py"],
                "after": ["p1"],
                "stage": "draft" if state == "draft" else "waiting",
                "clash_with": ["p1"],
            },
        ],
    }


def _session(
    sid: str,
    title: str,
    *,
    state: str = "working",
    why: str = "writing",
    line: str = "Writing file",
    order: int = 100,
    folder: str = "/work/harbor-api",
    updated_at: str = "2026-12-25T10:00:00Z",
    pinned: bool = False,
    group: dict[str, Any] | None = None,
    race: dict[str, Any] | None = None,
    next_step: dict[str, Any] | None = None,
    also: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    work: dict[str, Any] = {
        "state": state,
        "why": why,
        "line": line,
        "order": order,
        "next": next_step,
        "also": also or [],
    }
    if group is not None:
        work["group"] = group
    if race is not None:
        work["race"] = race
    return {
        "id": sid,
        "title": title,
        "workspace_path": folder,
        "copy_of": None,
        "agent_id": "claude",
        "model_id": "default",
        "agent_mode": "agent",
        "updated_at": updated_at,
        "is_active": state == "working",
        "pinned": pinned,
        "work": work,
    }


# ------------------------------------------------------- help, parsing, follow


def test_starting_hyg_does_not_load_the_server() -> None:
    result = subprocess.run(
        [sys.executable, "-c", (
            "import sys; from hypergravity_server.platform import names; names._NAMES = {}; "  # As in these tests.
            "from hypergravity_server.hyg.__main__ import HELP; "
            "assert 'fastapi' not in sys.modules and 'hypergravity_server.models' not in sys.modules; "
            "print(HELP, end='')"
        )],
        capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == HELP


def test_help_lines_and_follow_commands() -> None:
    for expected in (
        "hyg workers",
        "hyg race -a A -a B",
        "hyg race keep",
        "hyg race remove-loser",
        "hyg split [SESSION]",
        "--start [ID]",
        "--group [ID]",
        "--clean",
    ):
        assert expected in HELP
    for line in HELP.splitlines():
        assert len(line) <= 80, line

    assert not hasattr(hyg_words, "WORKERS_HANDOVER_USAGE")
    assert follow._COMMANDS["clean_switch"] == "hyg go --clean"
    assert follow._COMMANDS["keep_race"] == "hyg race keep"
    assert follow._COMMANDS["remove_loser"] == "hyg race remove-loser"
    assert follow._COMMANDS["split_plan"] == "hyg split"
    assert follow._COMMANDS["start_group"] == "hyg split --start"
    assert follow._COMMANDS["land_group"] == "hyg land --group"

    screen = Screen(out=io.StringIO(), err=io.StringIO())
    for do, title, expected_cmd in (
        ("clean_switch", "Clean handover", "hyg go --clean"),
        ("keep_race", "Keep Codex", "hyg race keep"),
        ("remove_loser", "Remove other copy", "hyg race remove-loser"),
        ("split_plan", "Split plan", "hyg split"),
        ("start_group", "Start 4 parts", "hyg split --start"),
        ("land_group", "Merge into main", "hyg land --group"),
    ):
        rendered = follow.proof_of(
            screen,
            {"state": "ready", "why": "checked", "line": "Ready", "next": {"do": do, "title": title}},
        )
        assert f"{title}: {expected_cmd}" in rendered

    rendered_clean_agent = follow.proof_of(
        screen,
        {
            "state": "needs_you",
            "why": "limit",
            "line": "Limit reached",
            "next": {"do": "clean_switch", "title": "Clean handover", "agent": "codex"},
        },
    )
    assert "Clean handover: hyg go --clean -a codex" in rendered_clean_agent


def test_argument_validation_rejects_bad_invocations() -> None:
    assert read(["workers", "--project", "/work/a", "--days", "14", "--json"])[0] == "workers"
    assert read(["workers", "--hand-over", "on"])[1].hand_over == "on"
    assert read(["race", "-a", "codex", "-a", "mac", "Fix backoff"])[1].agents == ["codex", "local"]
    assert read(["race", "keep", "race-1", "s-codex"])[0] == "race"
    assert read(["race", "remove-loser", "race-1"])[0] == "race"
    assert read(["split", "Search rewrite"])[1].target == ["Search rewrite"]
    assert read(["split", "--start", "grp-4a2b"])[1].start is True
    # What people read is "confirm". The value stays, and an older script goes on.
    for word in ("confirm", "agent"):
        assert read(["race", "-a", "codex", "-a", "mac", "--mode", word, "Fix backoff"])[1].mode == "agent"
        assert read(["split", "--mode", word, "Search rewrite"])[1].mode == "agent"
    assert read(["land", "--group", "grp-4a2b", "--json"])[1].group is True
    assert read(["go", "--clean", "-a", "codex", "--detach"])[1].clean is True

    bad_commands = [
        ["workers", "--days", "0"],
        ["workers", "--days", "366"],
        ["workers", "--hand-over", "maybe"],
        ["workers", "--hand-over", "on", "--project", "/work/a"],
        ["workers", "--hand-over", "off", "--days", "7"],
        ["race"],
        ["race", "-a", "codex", "Only one"],
        ["race", "-a", "a", "-a", "b", "-a", "c", "-a", "d", "Too many"],
        ["race", "-a", "codex", "-a", "claude", "-m", "only-one", "Mismatch"],
        ["race", "-a", "codex", "-a", "claude"],
        ["race", "keep", "../bad"],
        ["race", "keep", "race-1", "s1", "extra"],
        ["race", "keep", "-a", "codex", "race-1"],
        ["race", "remove-loser", "a/b"],
        ["race", "remove-loser", "-m", "x", "race-1"],
        ["race", "two", "words"],
        ["split", "--start", "--title", "No"],
        ["split", "--start", "--target", "main"],
        ["split", "--start", "--mode", "plan"],
        ["split", "--start", "g1", "g2"],
        ["split", "--start", "../g1"],
        ["land", "--group", "-m", "No message"],
        ["land", "--group", "g1", "g2"],
        ["land", "--group", "g/1"],
        ["go", "--clean", "-a", "codex", "extra words"],
        ["go", "--clean", "-a", "codex", "-m", "model"],
        ["go", "--clean", "-a", "codex", "--mode", "plan"],
        ["go", "--clean", "-a", "codex", "--effort", "high"],
        ["go", "--clean", "-a", "codex", "--edits"],
        ["go", "--clean", "-a", "codex", "--copy"],
    ]
    for bad in bad_commands:
        with pytest.raises(HygProblem):
            read(bad)


# ------------------------------------------------------------------ hyg workers


def test_hyg_views_and_theme(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        view = {"scope": "mine", "query": "fix"}
        if request.url.path == "/api/project":
            if request.method == "PATCH":
                assert json.loads(request.content) == {"save_view": view}
            return httpx.Response(200, json={"saved_views": [view]})
        assert request.url.path == "/api/project/requests" and request.url.params["view"] == "mine"
        return httpx.Response(200, json={"requests": [{"title": "Fix it"}, {"title": "Other"}]})

    code, out, _ = _run_cli(handler, ["views", "--requests", "mine", "--filter", "fix", "--json"])
    assert code == 0 and json.loads(out) == [{"scope": "mine", "query": "fix"}]
    code, out, _ = _run_cli(handler, ["views", "--open", "1", "--json"])
    assert code == 0 and json.loads(out)["requests"] == [{"title": "Fix it"}]
    theme = tmp_path / "theme.json"
    theme.write_text('{"include":"missing.json",/* file */"colors":{"focusBorder":"#adc","task":"never",}}')
    code, out, _ = _run_cli(handler, ["theme", str(theme)])
    assert code == 0 and json.loads(out) == {"colors": {"focusBorder": "#adc"}}


def test_report_previews_before_saving(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/diagnostics"
        return httpx.Response(200, json=dict(helper=[2], python=[3], macos=[26], programs=[],
                                             errors=[], memory=[], utc=100, extra="secret"))

    path = tmp_path / "support.json"
    args = ["report", "--save", str(path)]
    code, out, _ = _run_cli(handler, args, keyboard=_FakeKeyboard(["n"]))
    assert code != 0 and not path.exists() and "secret" not in out
    assert json.loads(out)["utc"] == 100
    code, out, _ = _run_cli(handler, args, keyboard=_FakeKeyboard(["y"]))
    assert code == 0 and path.read_text().strip() == out.strip()
    assert is_private(path)


def test_workers_output_json_and_handover_switch() -> None:
    calls: list[tuple[str, str, dict[str, str], Any]] = []
    sample = _sample_workers()

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        calls.append((request.method, request.url.path, dict(request.url.params), body))
        if request.method == "GET" and request.url.path == "/api/workers":
            return httpx.Response(200, json=sample)
        if request.method == "PATCH" and request.url.path == "/api/workers/settings":
            return httpx.Response(200, json={**sample["settings"], **body})
        raise AssertionError(request.url)

    code, out, err = _run_cli(handler, ["workers", "--project", "/work/harbor-api", "--days", "7"])
    assert code == 0 and err == ""
    assert calls[0] == ("GET", "/api/workers", {"days": "7", "path": os.path.abspath("/work/harbor-api")}, None)
    assert "Claude Code" in out and "Max" in out
    assert "5 hours: 92% used" in out
    assert "Running ahead of pace" in out
    assert "In harbor-api, 12 of 14 reached main, 14 min median, 2 rounds, 1 undone" in out
    assert "Room for long work" in out
    assert "No finished sessions yet" in out
    assert "signed out" in out
    assert "Suggesting Qwen3 14B for small fixes while Claude Code catches up" in out
    assert "Usage, last 7 days" in out
    assert "1.2M read, 84% cached, about $14.20 if billed by API" in out
    assert "420K read, $0" in out
    assert "Antigravity" in out and "Doesn’t report cost" in out
    assert "Hand over automatically when a limit is reached: off" in out
    assert "Suggest a model on this computer when a limit is low: on" in out

    jcode, jout, _ = _run_cli(handler, ["workers", "--json"])
    assert jcode == 0
    assert json.loads(jout)["advice"]["worker"] == "local"

    calls.clear()
    pcode, pout, _ = _run_cli(handler, ["workers", "--hand-over", "on"])
    assert pcode == 0
    assert calls == [("PATCH", "/api/workers/settings", {}, {"hand_over_auto": True})]
    assert "Auto handover is on" in pout

    pjcode, pjout, _ = _run_cli(handler, ["workers", "--hand-over", "off", "--json"])
    assert pjcode == 0
    assert json.loads(pjout)["hand_over_auto"] is False


def test_outlook_does_not_invent_a_fresh_week_after_reset() -> None:
    outlook = {"seen_at": 1, "left": 1, "resets_at": _future_ts(4)}
    assert workers._usage_parts({"outlook": outlook}) == ["Week: limit reset, not checked yet"]
    outlook["used_up_until"] = _future_ts(2)
    assert workers._usage_parts({"outlook": outlook})[0].startswith("Week: Used up, resets ")


def test_workers_missing_fields_escaping_and_errors() -> None:
    def sparse_handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(
            200,
            json={
                "agents": [
                    {"id": "a\x1b[31m1", "name": "Bad\u202eName", "state": "ready"},
                ],
                "advice": {"line": "Note\x1b[2K"},
            },
        )

    code, out, _ = _run_cli(sparse_handler, ["workers"])
    assert code == 0
    assert "\x1b" not in out and "\u202e" not in out
    assert "Bad\\u202eName" in out
    assert "No finished sessions yet" in out
    assert "No usage recorded in the last 7 days" in out

    empty_code, empty_out, _ = _run_cli(lambda req: httpx.Response(200, json={"agents": []}), ["workers"])
    assert empty_code == 0 and hyg_words.WORKERS_NONE in empty_out

    with pytest.raises(HygProblem, match="Update Hypergravity"):
        _run_cli(lambda req: httpx.Response(404, json={"detail": "Not Found"}), ["workers"])

    with pytest.raises(HygProblem, match="This can only be done on your computer"):
        _run_cli(
            lambda req: httpx.Response(403, json={"detail": "This can only be done on your computer."}),
            ["workers", "--hand-over", "on"],
        )


# -------------------------------------------------------------------- hyg race


def test_race_create_show_keep_and_remove_loser() -> None:
    calls: list[tuple[str, str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        calls.append((request.method, request.url.path, body))
        if request.method == "POST" and request.url.path == "/api/races":
            return httpx.Response(200, json=_sample_race())
        if request.method == "GET" and request.url.path == "/api/races/race-9f1c":
            return httpx.Response(200, json=_sample_race())
        if request.method == "POST" and request.url.path == "/api/races/race-9f1c/keep":
            return httpx.Response(200, json=_sample_race(kept=body["session_id"]))
        if request.method == "GET" and request.url.path == "/api/sessions":
            return httpx.Response(
                200,
                json={
                    "sessions": [
                        _session(
                            "s-codex-1",
                            "Retry",
                            folder=str(Path.cwd().resolve()),
                            race={"id": "race-9f1c", "recommended": True, "kept": False},
                        )
                    ]
                },
            )
        raise AssertionError(f"Unexpected {request.method} {request.url.path}")

    code, out, _ = _run_cli(handler, ["race", "-a", "codex", "-a", "mac", "Add retry backoff"])
    assert code == 0
    assert calls[0][0:2] == ("POST", "/api/races")
    assert calls[0][2]["prompt"] == "Add retry backoff"
    assert calls[0][2]["agents"] == [
        {"agent_id": "codex", "model_id": "default"},
        {"agent_id": "local", "model_id": "default"},
    ]
    assert "race-9f1c" in out
    assert "34 passed" in out and "+48 -12" in out and "recommended" in out
    assert "Passed all 34 checks with fewer changed lines." in out
    assert "hyg race keep race-9f1c SESSION" in out

    # Show by ID and --json.
    jcode, jout, _ = _run_cli(handler, ["race", "race-9f1c", "--json"])
    assert jcode == 0 and json.loads(jout)["id"] == "race-9f1c"

    # Keep resolves agent alias and prints remove-loser hint.
    calls.clear()
    kcode, kout, _ = _run_cli(handler, ["race", "keep", "race-9f1c", "codex"])
    assert kcode == 0
    assert calls[-1] == ("POST", "/api/races/race-9f1c/keep", {"session_id": "s-codex-1"})
    assert "kept" in kout and "hyg race remove-loser race-9f1c" in kout

    # Keep without session uses recommended_session_id.
    calls.clear()
    rcode, _, _ = _run_cli(handler, ["race", "keep", "race-9f1c"])
    assert rcode == 0
    assert calls[-1] == ("POST", "/api/races/race-9f1c/keep", {"session_id": "s-codex-1"})

    # Keep without race ID infers the undecided race in the current folder.
    calls.clear()
    icode, _, _ = _run_cli(handler, ["race", "keep"])
    assert icode == 0
    assert calls[-1] == ("POST", "/api/races/race-9f1c/keep", {"session_id": "s-codex-1"})

    # Keep without recommendation requires explicit session.
    with pytest.raises(HygProblem, match="Specify which session"):
        _run_cli(
            lambda req: httpx.Response(200, json=_sample_race(rec=None)),
            ["race", "keep", "race-9f1c"],
        )

    # remove-loser refuses before winner is chosen.
    with pytest.raises(HygProblem, match="Choose a winner first"):
        _run_cli(handler, ["race", "remove-loser", "race-9f1c"])

    # remove-loser requires terminal confirmation, declines cleanly, and sends confirm=True on yes.
    rm_calls: list[tuple[str, str, Any]] = []

    def decided_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        rm_calls.append((request.method, request.url.path, body))
        if request.method == "GET" and request.url.path == "/api/races/race-9f1c":
            return httpx.Response(200, json=_sample_race(kept="s-codex-1"))
        if request.method == "POST" and request.url.path == "/api/races/race-9f1c/remove-loser":
            return httpx.Response(200, json=_sample_race(kept="s-codex-1", removed=True))
        raise AssertionError(request.url.path)

    with pytest.raises(NotConfirmed, match="Needs confirmation in a terminal"):
        _run_cli(decided_handler, ["race", "remove-loser", "race-9f1c"], keyboard=None)
    assert all(m != "POST" for m, _, _ in rm_calls)

    rm_calls.clear()
    dcode, _, _ = _run_cli(
        decided_handler,
        ["race", "remove-loser", "race-9f1c"],
        keyboard=_FakeKeyboard(["n"]),
    )
    assert dcode == 1
    assert all(m != "POST" for m, _, _ in rm_calls)

    rm_calls.clear()
    ycode, yout, yerr = _run_cli(
        decided_handler,
        ["race", "remove-loser", "race-9f1c"],
        keyboard=_FakeKeyboard(["y"]),
    )
    assert ycode == 0
    assert rm_calls[-1] == ("POST", "/api/races/race-9f1c/remove-loser", {"confirm": True})
    assert "Copy removed" in yout
    assert "race-9f1c" in yerr
    assert "Keeping: s-co  codex" in yerr
    assert "s-cl  claude" in yerr

    # Already removed exits 0 without prompting or posting.
    done_calls: list[str] = []

    def already_handler(request: httpx.Request) -> httpx.Response:
        done_calls.append(request.method)
        return httpx.Response(200, json=_sample_race(kept="s-codex-1", removed=True))

    acode, aout, _ = _run_cli(already_handler, ["race", "remove-loser", "race-9f1c"], keyboard=None)
    assert acode == 0 and done_calls == ["GET"] and "Copy removed" in aout

    # Specific loser sends session_id alongside confirm=True.
    rm_calls.clear()
    scode, _, _ = _run_cli(
        decided_handler,
        ["race", "remove-loser", "race-9f1c", "claude"],
        keyboard=_FakeKeyboard(["y"]),
    )
    assert scode == 0
    assert rm_calls[-1] == (
        "POST",
        "/api/races/race-9f1c/remove-loser",
        {"confirm": True, "session_id": "s-claude-2"},
    )

    with pytest.raises(HygProblem, match="Update Hypergravity"):
        _run_cli(lambda req: httpx.Response(404, json={"detail": "Not Found"}), ["race", "race-9f1c"])


def test_infer_race_id_aggregates_per_race_and_rejects_ambiguity() -> None:
    cwd = str(Path.cwd().resolve())

    # Decided race-1 has a newer losing session with kept=False; undecided race-2 is older.
    def decided_and_undecided(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/api/sessions":
            return httpx.Response(
                200,
                json={
                    "sessions": [
                        _session(
                            "s-b", "Loser 1", folder=cwd, updated_at="2026-12-25T12:00:00Z",
                            race={"id": "race-1", "recommended": False, "kept": False},
                        ),
                        _session(
                            "s-a", "Winner 1", folder=cwd, updated_at="2026-12-25T11:00:00Z",
                            race={"id": "race-1", "recommended": True, "kept": True},
                        ),
                        _session(
                            "s-c", "Entry 2", folder=cwd, updated_at="2026-12-25T10:00:00Z",
                            race={"id": "race-2", "recommended": True, "kept": False},
                        ),
                    ]
                },
            )
        if request.method == "GET" and request.url.path == "/api/races/race-1":
            return httpx.Response(
                200,
                json={
                    "id": "race-1",
                    "kept_session_id": "s-a",
                    "recommended_session_id": "s-a",
                    "entries": [
                        {"session_id": "s-a", "agent_id": "codex", "copy_removed": False},
                        {"session_id": "s-b", "agent_id": "claude", "copy_removed": False},
                    ],
                },
            )
        if request.method == "GET" and request.url.path == "/api/races/race-2":
            return httpx.Response(
                200,
                json={
                    "id": "race-2",
                    "kept_session_id": None,
                    "recommended_session_id": "s-c",
                    "entries": [
                        {"session_id": "s-c", "agent_id": "codex", "copy_removed": False},
                        {"session_id": "s-d", "agent_id": "claude", "copy_removed": False},
                    ],
                },
            )
        if request.method == "POST" and request.url.path == "/api/races/race-2/keep":
            return httpx.Response(200, json={"id": "race-2", "kept_session_id": "s-c", "entries": []})
        if request.method == "POST" and request.url.path == "/api/races/race-1/remove-loser":
            return httpx.Response(200, json={"id": "race-1", "kept_session_id": "s-a", "entries": []})
        raise AssertionError(f"Unexpected {request.method} {request.url.path}")

    kcode, kout, _ = _run_cli(decided_and_undecided, ["race", "keep"])
    assert kcode == 0 and "race-2" in kout

    rcode, rout, rerr = _run_cli(
        decided_and_undecided, ["race", "remove-loser"], keyboard=_FakeKeyboard(["y"])
    )
    assert rcode == 0 and "race-1" in rout and "race-1" in rerr and "s-b" in rerr

    # Decided race-1 with its winner archived leaves only kept=False active session s-b.
    def archived_winner(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/api/sessions":
            return httpx.Response(
                200,
                json={
                    "sessions": [
                        _session(
                            "s-b", "Loser 1", folder=cwd, updated_at="2026-12-25T12:00:00Z",
                            race={"id": "race-1", "recommended": False, "kept": False},
                        ),
                        _session(
                            "s-c", "Entry 2", folder=cwd, updated_at="2026-12-25T10:00:00Z",
                            race={"id": "race-2", "recommended": True, "kept": False},
                        ),
                    ]
                },
            )
        return decided_and_undecided(request)

    akcode, akout, _ = _run_cli(archived_winner, ["race", "keep"])
    assert akcode == 0 and "race-2" in akout

    arcode, arout, _ = _run_cli(
        archived_winner, ["race", "remove-loser"], keyboard=_FakeKeyboard(["y"])
    )
    assert arcode == 0 and "race-1" in arout

    # Two undecided races require an explicit race ID for keep.
    def two_undecided(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/sessions":
            return httpx.Response(
                200,
                json={
                    "sessions": [
                        _session("s-1", "R1", folder=cwd, race={"id": "race-1", "kept": False}),
                        _session("s-2", "R2", folder=cwd, race={"id": "race-2", "kept": False}),
                    ]
                },
            )
        return httpx.Response(200, json={"id": request.url.path.rsplit("/", 1)[-1], "kept_session_id": None, "entries": []})

    with pytest.raises(HygProblem, match=r"Multiple races match[\s\S]*race-1[\s\S]*race-2"):
        _run_cli(two_undecided, ["race", "keep"])

    # Two decided races (even if the newer one already removed its loser) require an explicit ID.
    def two_decided(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/sessions"
        return httpx.Response(
            200,
            json={
                "sessions": [
                    _session("s-1", "R1", folder=cwd, updated_at="2026-12-25T12:00:00Z", race={"id": "race-1", "kept": True}),
                    _session("s-2", "R2", folder=cwd, updated_at="2026-12-25T10:00:00Z", race={"id": "race-2", "kept": True}),
                ]
            },
        )

    with pytest.raises(HygProblem, match=r"Multiple races match[\s\S]*race-1[\s\S]*race-2"):
        _run_cli(two_decided, ["race", "remove-loser"])

    # Control chars in race and agent IDs are escaped in the remove-loser confirmation preview.
    def escaped_race(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "id": "race-esc",
                    "kept_session_id": "s-win1",
                    "entries": [
                        {"session_id": "s-win1", "agent_id": "codex\x1b[31m", "copy_removed": False},
                        {"session_id": "s-los1", "agent_id": "claude\u202e", "copy_removed": False},
                    ],
                },
            )
        raise AssertionError("Should not POST when declined")

    ecode, _, eerr = _run_cli(escaped_race, ["race", "remove-loser", "race-esc"], keyboard=_FakeKeyboard(["n"]))
    assert ecode == 1
    assert "\x1b" not in eerr and "\u202e" not in eerr
    assert "codex\\u001b[31m" in eerr and "claude\\u202e" in eerr


# ------------------------------------------------------- hyg split & land --group


def test_split_propose_start_and_land_group() -> None:
    calls: list[tuple[str, str, dict[str, str], Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        calls.append((request.method, request.url.path, dict(request.url.params), body))
        if request.method == "GET" and request.url.path == "/api/sessions":
            return httpx.Response(
                200,
                json={"sessions": [_session("s-plan", "Search plan", folder="/work/harbor-api")]},
            )
        if request.method == "POST" and request.url.path == "/api/groups/propose":
            return httpx.Response(200, json=_sample_group("draft"))
        if request.method == "GET" and request.url.path == "/api/groups/grp-4a2b":
            return httpx.Response(200, json=_sample_group("draft"))
        if request.method == "GET" and request.url.path == "/api/groups":
            return httpx.Response(200, json={"groups": [_sample_group("draft")]})
        if request.method == "POST" and request.url.path == "/api/groups/grp-4a2b/start":
            return httpx.Response(200, json=_sample_group("working"))
        if request.method == "POST" and request.url.path == "/api/groups/grp-4a2b/land":
            return httpx.Response(200, json=_sample_group("landed"))
        raise AssertionError(f"Unexpected {request.method} {request.url.path}")

    # Propose by session ID starts nothing.
    code, out, _ = _run_cli(handler, ["split", "s-plan", "--title", "Search rewrite", "--target", "main"])
    assert code == 0
    assert calls[1][0:2] == ("POST", "/api/groups/propose")
    assert calls[1][3] == {
        "session_id": "s-plan",
        "project": "/work/harbor-api",
        "agent_mode": "agent",
        "title": "Search rewrite",
        "target": "main",
    }
    assert "Search rewrite" in out and "grp-4a2b" in out
    assert "touches: parser.py" in out and "after: p1" in out and "may clash with: p1" in out
    assert "hyg split --start grp-4a2b" in out

    # Start requires terminal confirmation.
    calls.clear()
    with pytest.raises(NotConfirmed, match="Needs confirmation in a terminal"):
        _run_cli(handler, ["split", "--start", "grp-4a2b"], keyboard=None)
    assert all(path != "/api/groups/grp-4a2b/start" for _, path, _, _ in calls)

    calls.clear()
    dcode, _, _ = _run_cli(handler, ["split", "--start", "grp-4a2b"], keyboard=_FakeKeyboard(["n"]))
    assert dcode == 1
    assert all(path != "/api/groups/grp-4a2b/start" for _, path, _, _ in calls)

    calls.clear()
    ycode, yout, yerr = _run_cli(
        handler,
        ["split", "--start", "grp-4a2b", "--json"],
        keyboard=_FakeKeyboard(["y"]),
    )
    assert ycode == 0
    assert json.loads(yout)["state"] == "working"
    assert "Parse input" in yerr and "Start 2 parts in separate copies?" in yerr
    assert calls[-1][0:2] == ("POST", "/api/groups/grp-4a2b/start")

    # Start without ID resolves the single draft group in folder.
    calls.clear()
    acode, _, _ = _run_cli(handler, ["split", "--start"], keyboard=_FakeKeyboard(["y"]))
    assert acode == 0
    assert calls[0][0:2] == ("GET", "/api/groups")
    assert calls[-1][0:2] == ("POST", "/api/groups/grp-4a2b/start")

    # Start rejects already started group.
    with pytest.raises(HygProblem, match="already started"):
        _run_cli(
            lambda req: httpx.Response(200, json=_sample_group("working")),
            ["split", "--start", "grp-4a2b"],
            keyboard=_FakeKeyboard(["y"]),
        )

    # land --group with explicit ID.
    calls.clear()
    with pytest.raises(NotConfirmed, match="terminal"):
        _run_cli(handler, ["land", "--group", "grp-4a2b"])
    assert calls == []
    calls.clear()
    lcode, lout, _ = _run_cli(handler, ["land", "--yes", "--group", "grp-4a2b"])
    assert lcode == 0
    assert calls == [("POST", "/api/groups/grp-4a2b/land", {}, {})]
    assert "landed" in lout

    # land --group returning failed exits 1.
    fcode, fout, _ = _run_cli(
        lambda req: httpx.Response(200, json=_sample_group("failed", error="Clash in parser.py.")),
        ["land", "--yes", "--group", "grp-4a2b"],
    )
    assert fcode == 1 and "Clash in parser.py." in fout

    # land --group without ID picks unique ready group.
    def ready_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/api/groups":
            return httpx.Response(200, json={"groups": [_sample_group("ready")]})
        if request.method == "POST" and request.url.path == "/api/groups/grp-4a2b/land":
            return httpx.Response(200, json=_sample_group("landed"))
        raise AssertionError(request.url.path)

    rlcode, rlout, _ = _run_cli(ready_handler, ["land", "--yes", "--group", "--json"])
    assert rlcode == 0 and json.loads(rlout)["state"] == "landed"

    with pytest.raises(HygProblem, match="No split plan is ready"):
        _run_cli(lambda req: httpx.Response(200, json={"groups": [_sample_group("working")]}), ["land", "--yes", "--group"])

    with pytest.raises(HygProblem, match="Update Hypergravity"):
        _run_cli(lambda req: httpx.Response(404, json={"detail": "Not Found"}), ["land", "--yes", "--group", "grp-4a2b"])


def test_land_group_rejects_multiple_ready_and_talk_leaves_session_empty() -> None:
    cwd = str(Path.cwd().resolve())
    land_posts: list[str] = []

    def two_ready_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/api/groups":
            return httpx.Response(
                200,
                json={
                    "groups": [
                        {**_sample_group("ready"), "id": "grp-aaaa", "title": "First plan"},
                        {**_sample_group("ready"), "id": "grp-bbbb", "title": "Second plan"},
                    ]
                },
            )
        if request.method == "GET" and request.url.path == "/api/sessions":
            return httpx.Response(
                200,
                json={
                    "sessions": [
                        {
                            **_session(
                                "s-b1", "Second part", folder="/copies/b1",
                                updated_at="2026-12-25T12:00:00Z",
                                group={"id": "grp-bbbb", "title": "Second plan", "part": 1, "of": 1},
                                next_step={"do": "land_group", "title": "Merge into main"},
                            ),
                            "copy_of": cwd,
                        },
                        {
                            **_session(
                                "s-a1", "First part", folder="/copies/a1",
                                updated_at="2026-12-25T11:00:00Z",
                                group={"id": "grp-aaaa", "title": "First plan", "part": 1, "of": 1},
                                next_step={"do": "land_group", "title": "Merge into main"},
                            ),
                            "copy_of": cwd,
                        },
                    ]
                },
            )
        if request.method == "POST" and request.url.path.endswith("/land"):
            land_posts.append(request.url.path)
            return httpx.Response(200, json=_sample_group("landed"))
        raise AssertionError(request.url.path)

    with pytest.raises(HygProblem, match=r"Multiple split plans are ready[\s\S]*grp-aaaa[\s\S]*grp-bbbb"):
        _run_cli(two_ready_handler, ["land", "--yes", "--group"])
    assert land_posts == []

    # When only one ready group has a session in the current folder, select it cleanly.
    def one_matching_here(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/api/sessions":
            return httpx.Response(
                200,
                json={
                    "sessions": [
                        {
                            **_session(
                                "s-a1", "First part", folder=cwd,
                                group={"id": "grp-aaaa", "title": "First plan", "part": 1, "of": 1},
                                next_step={"do": "land_group", "title": "Merge into main"},
                            ),
                            "copy_of": "/other/project",
                        }
                    ]
                },
            )
        return two_ready_handler(request)

    one_code, _, _ = _run_cli(one_matching_here, ["land", "--yes", "--group"])
    assert one_code == 0 and land_posts == ["/api/groups/grp-aaaa/land"]

    # Interactive /land --group must not inject the active session ID as the group ID.
    inputs = iter(["hi", "/land --group", "/archive"])
    seen: list[tuple[Any, list[str], bool]] = []
    screen = Screen(out=io.StringIO(), err=io.StringIO())
    _, first_args, _ = read(["run"])

    def fake_input() -> str:
        try:
            return next(inputs)
        except StopIteration as exc:
            raise EOFError from exc

    def fake_start(args: Any, command: Any, scr: Screen) -> int:
        del scr
        if getattr(command, "__name__", "") == "turn":
            asyncio.run(command(Desk(None, screen, None, args)))  # type: ignore[arg-type]
        else:
            seen.append((command, list(getattr(args, "session", ())), bool(getattr(args, "group", False))))
        return 0

    with (
        patch.object(hyg_main, "_one_message", side_effect=fake_input),
        patch.object(hyg_main, "_start", side_effect=fake_start),
        patch.object(commands, "begin", new=AsyncMock(return_value={"id": "abcd1234-5678"})),
        patch.object(commands, "follow", new=AsyncMock(return_value=0)),
    ):
        assert hyg_main.talk(first_args, screen) == 0

    assert seen == [
        (hyg_main._land, [], True),
        (commands.archive, ["abcd1234-5678"], False),
    ]


# --------------------------------------------------------------- hyg go --clean


def test_go_clean_probes_workers_and_sends_switch_clean() -> None:
    calls: list[tuple[str, str, Any]] = []

    def old_helper(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path, None))
        if request.url.path == "/api/workers":
            return httpx.Response(404, json={"detail": "Not Found"})
        raise AssertionError("Must not call /do on older helper")

    with pytest.raises(HygProblem, match="Update Hypergravity"):
        _run_cli(old_helper, ["go", "--clean", "-a", "codex"])
    assert calls == [("GET", "/api/workers", None)]

    calls.clear()
    limit_session = _session(
        "abcd1234",
        "Importer retry",
        state="needs_you",
        why="limit",
        line="Claude Code limit resets at 4:00 PM",
        folder=str(Path.cwd().resolve()),
        next_step={"do": "switch", "title": "Use Codex", "agent": "codex"},
        also=[{"do": "clean_switch", "title": "Clean handover"}],
    )

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        calls.append((request.method, request.url.path, body))
        if request.method == "GET" and request.url.path == "/api/workers":
            return httpx.Response(200, json=_sample_workers())
        if request.method == "GET" and request.url.path == "/api/sessions":
            return httpx.Response(200, json={"sessions": [limit_session]})
        if request.method == "POST" and request.url.path == "/api/sessions/abcd1234/do":
            return httpx.Response(
                200,
                json={"state": "working", "why": "writing", "line": "Handing over to Codex", "next": None},
            )
        raise AssertionError(request.url.path)

    code, out, err = _run_cli(handler, ["go", "--clean", "-a", "codex", "--detach", "--json"])
    assert code == 0 and err == ""
    assert calls[-1] == (
        "POST",
        "/api/sessions/abcd1234/do",
        {"do": "switch", "agent": "codex", "clean": True, "why": "limit"},
    )
    assert json.loads(out)["line"] == "Handing over to Codex"

    # Inferred agent from work.next.agent works without -a.
    calls.clear()
    inf_code, _, _ = _run_cli(handler, ["go", "--clean", "--detach", "--json"])
    assert inf_code == 0
    assert calls[-1] == (
        "POST",
        "/api/sessions/abcd1234/do",
        {"do": "switch", "agent": "codex", "clean": True, "why": "limit"},
    )

    # Non-limit session omits `why: "limit"` and attaches via follow().
    calls.clear()
    ready_session = _session(
        "wxyz9999",
        "Cleanup",
        state="ready",
        why="checked",
        folder=str(Path.cwd().resolve()),
    )

    def ready_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        calls.append((request.method, request.url.path, body))
        if request.url.path == "/api/workers":
            return httpx.Response(200, json=_sample_workers())
        if request.url.path == "/api/sessions":
            return httpx.Response(200, json={"sessions": [ready_session]})
        return httpx.Response(200, json={"state": "working", "why": "writing", "line": "Working", "next": None})

    with patch.object(commands, "follow", new=AsyncMock(return_value=0)) as fake_follow:
        fcode, _, _ = _run_cli(ready_handler, ["go", "--clean", "-a", "codex"])
    assert fcode == 0
    fake_follow.assert_awaited_once()
    assert calls[-1] == (
        "POST",
        "/api/sessions/wxyz9999/do",
        {"do": "switch", "agent": "codex", "clean": True},
    )

    # Missing agent when neither -a nor work.next.agent is present raises clearly.
    with pytest.raises(HygProblem, match="Choose an agent"):
        _run_cli(ready_handler, ["go", "--clean"])


# --------------------------------------------------------------- hyg ls nesting


def test_ls_nests_groups_under_worst_state_and_keeps_single_part_inline() -> None:
    grp = {"id": "grp-4a2b", "title": "Search rewrite", "part": 1, "of": 4, "waits_for": None}
    sessions = [
        _session(
            "s-part-2",
            "Search rewrite: Index tokens",
            state="working",
            why="writing",
            line="Waiting",
            order=300,
            group={**grp, "part": 2, "waits_for": "Parse input"},
        ),
        _session(
            "s-part-1",
            "Search rewrite: Parse input",
            state="needs_you",
            why="checks_failed",
            line="1 of 4 checks failed",
            order=50,
            group={**grp, "part": 1},
            next_step={"do": "fix_checks", "title": "Fix checks"},
        ),
        _session(
            "s-part-3",
            "Search rewrite: Rank results",
            state="working",
            why="writing",
            line="Writing ranker.py",
            order=310,
            group={**grp, "part": 3},
        ),
        _session(
            "s-single",
            "Solo fix",
            state="ready",
            why="checked",
            line="2 checks passed",
            order=200,
            group={"id": "grp-solo", "title": "Solo", "part": 1, "of": 1, "waits_for": None},
        ),
        _session(
            "s-plain",
            "Standalone task",
            state="done",
            why="answered",
            line="Answered",
            order=400,
        ),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(200, json={"sessions": sessions, "archived_count": 0})

    code, out, _ = _run_cli(handler, ["ls"])
    assert code == 0
    lines = out.splitlines()
    # Worst state of Search rewrite is Needs you, so the group header sits under Needs you.
    assert lines[0] == "Needs you"
    assert "Search rewrite (4 parts)" in lines[1]
    assert "1 needs you, 1 working, 1 waiting for Parse input" in lines[2]
    # Child rows are indented and strip the redundant group title prefix.
    assert lines[3].startswith("  ") and "Parse input" in lines[3] and "Search rewrite:" not in lines[3]
    assert lines[5].startswith("  ") and "Index tokens" in lines[5]
    assert lines[7].startswith("  ") and "Rank results" in lines[7]
    # Single-part group renders inline under Ready without a group header.
    assert "Solo (1 part)" not in out
    assert "Ready" in out and "Solo fix" in out
    assert "Done" in out and "Standalone task" in out

    # Project grouping nests groups too and counts every member.
    pcode, pout, _ = _run_cli(handler, ["ls", "--project"])
    assert pcode == 0
    assert "harbor-api  5" in pout
    assert "Search rewrite (4 parts)" in pout

    # JSON output stays a flat list of sessions preserving work.group.
    jcode, jout, _ = _run_cli(handler, ["ls", "--json"])
    assert jcode == 0
    decoded = json.loads(jout)
    assert len(decoded) == 5
    assert any((s.get("work") or {}).get("group", {}).get("id") == "grp-4a2b" for s in decoded)


def test_ls_keeps_groups_whole_at_cap_and_handles_multiple_blockers() -> None:
    standalone = [
        _session(f"solo-{i:02d}", f"Task {i}", state="ready", why="checked", order=i)
        for i in range(14)
    ]
    two_part = [
        _session(
            "g-1", "Search rewrite: Part 1", state="done", why="answered", line="Answered",
            order=100, group={"id": "grp-end", "title": "Search rewrite", "part": 1, "of": 2},
        ),
        _session(
            "g-2", "Search rewrite: Part 2", state="done", why="answered", line="Answered",
            order=101, group={"id": "grp-end", "title": "Search rewrite", "part": 2, "of": 2},
        ),
    ]

    code, out, _ = _run_cli(
        lambda req: httpx.Response(200, json={"sessions": [*standalone, *two_part], "archived_count": 0}),
        ["ls"],
    )
    assert code == 0
    assert "Search rewrite (2 parts)" not in out
    assert "\nDone\n" not in out
    assert "2 more: hyg ls --all" in out

    all_code, all_out, _ = _run_cli(
        lambda req: httpx.Response(200, json={"sessions": [*standalone, *two_part], "archived_count": 0}),
        ["ls", "--all"],
    )
    assert all_code == 0
    assert "Done\n" in all_out and "Search rewrite (2 parts)" in all_out
    assert "Part 1" in all_out and "Part 2" in all_out

    # A single group larger than the 15-session cap stays intact without a misleading footer.
    big_group = [
        _session(
            f"big-{i:02d}", f"Big: Step {i}", state="working", why="writing", order=i,
            group={"id": "grp-big", "title": "Big", "part": i, "of": 16},
        )
        for i in range(1, 17)
    ]
    big_code, big_out, _ = _run_cli(
        lambda req: httpx.Response(200, json={"sessions": big_group, "archived_count": 0}),
        ["ls"],
    )
    assert big_code == 0 and "Big (16 parts)" in big_out and "Step 16" in big_out
    assert "more:" not in big_out

    # Multiple distinct blockers print "N waiting" instead of misattributing the first blocker.
    diff_blockers = [
        _session(
            "w-1", "Plan: Parse", state="working", why="writing", order=1,
            group={"id": "grp-w", "title": "Plan", "part": 1, "of": 3, "waits_for": None},
        ),
        _session(
            "w-2", "Plan: Index", state="working", why="writing", order=2,
            group={"id": "grp-w", "title": "Plan", "part": 2, "of": 3, "waits_for": "Parse input"},
        ),
        _session(
            "w-3", "Plan: Rank", state="working", why="writing", order=3,
            group={"id": "grp-w", "title": "Plan", "part": 3, "of": 3, "waits_for": "Build schema"},
        ),
    ]
    wcode, wout, _ = _run_cli(
        lambda req: httpx.Response(200, json={"sessions": diff_blockers, "archived_count": 0}),
        ["ls"],
    )
    assert wcode == 0
    assert "1 working, 2 waiting" in wout
    assert "waiting for Parse input" not in wout

    same_blocker = [
        _session(
            "s-1", "Plan: Index", state="working", why="writing", order=1,
            group={"id": "grp-s", "title": "Plan", "part": 1, "of": 2, "waits_for": "Parse input"},
        ),
        _session(
            "s-2", "Plan: Rank", state="working", why="writing", order=2,
            group={"id": "grp-s", "title": "Plan", "part": 2, "of": 2, "waits_for": "Parse input"},
        ),
    ]
    scode, sout, _ = _run_cli(
        lambda req: httpx.Response(200, json={"sessions": same_blocker, "archived_count": 0}),
        ["ls"],
    )
    assert scode == 0 and "2 waiting for Parse input" in sout


def test_usage_follows_plan_accounts_and_keeps_local_history() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/workers"
        cost = {"by_day": [{"day": "2026-12-10", "tokens_in": 7}]}
        return httpx.Response(200, json={"agents": [
            {"id": "local", "cost": cost},
            {"id": "personal", "state": "signed_out", "name": "Claude", "cost": cost},
            {"id": "team", "name": "Claude", "label": "Work", "kind": "account",
             "state": "ready", "parent_id": "claude", "cost": cost},
        ]})

    code, out, _ = _run_cli(handler, ["usage", "--by", "model"])
    assert code == 0 and out.index("Claude, Work") < out.index("local") < out.index("personal")
    _, out, _ = _run_cli(handler, ["usage", "--json"])
    assert [row["agent_id"] for row in json.loads(out)["usage"]] == ["team", "local", "personal"]


def test_usage_by_model() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/workers" and request.url.params["days"] == "7"
        day = {"day": "2026-12-10", "by_model": [
            {"model_id": "small", "tokens_in": 10, "tokens_cached": 5, "tokens_out": 3, "estimated_usd": 0.1},
            {"model_id": "large", "tokens_in": 5, "tokens_cached": 0, "tokens_out": 7, "estimated_usd": None},
        ]}
        return httpx.Response(200, json={"agents": [{"id": "a", "cost": {"by_day": [day]}}]})

    code, out, err = _run_cli(handler, ["usage", "--by", "model"])
    assert code == 0 and err == ""
    assert "2026-12-10" in out and "small" in out and "50% cached" in out and "3 written" in out
    assert "large" in out and out.count("about") == 1
    code, out, err = _run_cli(handler, ["usage", "--by", "model", "--json"])
    rows = json.loads(out)["usage"]
    assert code == 0 and [r["model_id"] for r in rows] == ["small", "large"]
    assert rows[0]["is_estimate"] and rows[1]["estimated_usd"] is None


def test_terminal_theme_is_a_choice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hypergravity_server.hyg import theme

    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(tmp_path / "config.json"))
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.delenv("NO_COLOR", raising=False)
    file = tmp_path / "theme.json"
    file.write_text('{"include":"ignored", "colors":{"focusBorder":"#1230", "button.background":"#abc",'
                    '"editorGutter.addedBackground":"#f0804099"}}')

    def offline(request: httpx.Request) -> httpx.Response:
        pytest.fail("Theme import should stay local")

    assert _run_cli(offline, ["theme", str(file)])[0] == 0 and not theme.chosen()
    assert _run_cli(offline, ["theme", str(file), "--use"])[0] == 0
    saved = tmp_path / "config.json.colors"
    assert json.loads(saved.read_text()) == {"accent": 0xaabbcc, "good": 0xf08040}
    with patch("hypergravity_server.hyg.screen._shows", return_value=True):
        screen = Screen(io.StringIO(), io.StringIO())
        assert screen.accent("abc") == "\033[38;2;170;187;204mabc\033[39m"
        assert "\033[38;2;240;128;64m" in screen.counts(2, 0)
        monkeypatch.setenv("NO_COLOR", "1")
        assert Screen(io.StringIO(), io.StringIO()).accent("abc") == "abc"
    assert Screen(io.StringIO(), io.StringIO()).accent("abc") == "abc"
    saved.write_text(json.dumps({"good": "\033[2J", "bad": -5}))
    assert theme.chosen() == {}
    assert _run_cli(offline, ["theme", "--reset"])[0] == 0 and not saved.exists()


def test_open_saved_page() -> None:
    def remote(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/project":
            assert "page" not in request.url.params
            return httpx.Response(200, json={"saved_views": [
                {"scope": "issues", "query": "bug"}, {"scope": "review", "query": "test"},
            ]})
        if request.url.path == "/api/project/issues":
            assert request.url.params["page"] == "2" and request.url.params["q"] == "bug"
            return httpx.Response(200, json={"issues": [{"number": 5, "title": "Bug"}]})
        assert request.url.params["page"] == "3" and request.url.params["view"] == "review"
        return httpx.Response(200, json={"requests": [{"number": 7, "title": "Test"}, {"number": 8, "title": "Other"}]})

    code, out, _ = _run_cli(remote, ["views", "--open", "1", "--page", "2"])
    assert code == 0 and "#5" in out
    code, out, _ = _run_cli(remote, ["views", "--open", "2", "--page", "3"])
    assert code == 0 and "#7" in out and "#8" not in out
