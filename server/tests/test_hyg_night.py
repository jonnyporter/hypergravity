"""Tests for `hyg night`, `hyg week`, and `hyg rules suggest`."""

from __future__ import annotations

import asyncio
import io
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from hyg_review import run_review, with_preview

from hypergravity_server.hyg.confirm import NotConfirmed
from hypergravity_server import words
from hypergravity_server.hyg import night, rules, week
from hypergravity_server.hyg import words as hyg_words
from hypergravity_server.hyg.__main__ import HELP, main, read
from hypergravity_server.hyg.commands import Desk
from hypergravity_server.hyg.mac import HygProblem, Mac
from hypergravity_server.hyg.screen import Screen


class _FakeKeyboard:
    def __init__(self, *, keys: list[str] | None = None) -> None:
        self._keys = list(keys or ())
        self.allowed_history: list[str] = []

    async def key(self, allowed: str, *, wait: float | None = None) -> str:
        self.allowed_history.append(allowed)
        if not self._keys:
            raise EOFError
        pressed = self._keys.pop(0)
        assert pressed in allowed, f"{pressed!r} not in allowed {allowed!r}"
        return pressed

    async def line(self, *, or_empty: bool = False) -> str:
        raise EOFError


def _run_hyg(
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
            base_url="http://127.0.0.1",
            transport=httpx.MockTransport(with_preview(handler)),
        )
        async with Mac("http://127.0.0.1", "tok", client=client) as mac:
            desk = Desk(mac, screen, keyboard, args)  # type: ignore[arg-type]
            return await run_review(action(desk), err)  # type: ignore[arg-type]

    code = asyncio.run(go())
    return code, out.getvalue(), err.getvalue()


def _sample_status(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "shift": {
            "id": "ns-1",
            "state": "draft",
            "morning_hour": 7,
            "disk_floor_gb": 5.0,
            "only_when_idle": False,
            "stop_reason": None,
        },
        "power": {
            "can_start": True,
            "can_start_local": True,
            "max_parallel": 2,
            "reason": None,
            "disk_low_path": None,
            "summary": "Disk space 42.1 GB free (floor 5.0 GB), plugged in, cool, idle 12 min",
        },
        "settings": {
            "morning_hour": 7,
            "disk_floor_gb": 5.0,
            "only_when_idle": False,
        },
        "disk_paused": False,
        "queued_count": 2,
        "tasks": [
            {
                "id": "nt-1",
                "project": "/work/harbor-api",
                "title": "Fix CSV header wrap",
                "state": "queued",
                "defer_reason": None,
                "outcome_reason": None,
                "pending_text": None,
            },
            {
                "id": "nt-2",
                "project": "/work/billing",
                "title": "Rename fee column",
                "state": "waiting",
                "defer_reason": "Codex limit resets Monday",
                "outcome_reason": None,
                "pending_text": None,
            },
        ],
        "last_report": {
            "shift_id": "ns-0",
            "is_unread": True,
            "ended_at": "2026-12-26T05:12:00Z",
            "stop_reason": None,
            "ready_count": 2,
            "needs_you_count": 1,
            "not_done_count": 1,
            "estimated_usd": 0.42,
            "duration_seconds": 6480,
        },
        "night_keep_awake": False,
    }
    payload.update(overrides)
    return payload


def _sample_plan(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "plan_hash": "c3f8a1",
        "morning_target": "2026-12-27T07:00:00-07:00",
        "fits_count": 1,
        "waits_count": 1,
        "not_touched": list(words.NIGHT_NOT_TOUCHED),
        "items": [
            {
                "id": "nt-1",
                "position": 1,
                "project": "/work/harbor-api",
                "title": "Fix CSV header wrap",
                "assigned_agent": "local",
                "agent_name": "Qwen3 14B",
                "agent_mode": "agent",
                "sandbox_policy": "workspace",
                "auto_approve": True,
                "fit": "fits",
                "reason": "Free on this Mac",
            },
            {
                "id": "nt-2",
                "position": 2,
                "project": "/work/billing",
                "title": "Rename fee column",
                "assigned_agent": "codex",
                "agent_name": "Codex",
                "agent_mode": "agent",
                "sandbox_policy": "workspace",
                "auto_approve": True,
                "fit": "waits",
                "reason": "Codex limit resets Monday",
            },
        ],
    }
    payload.update(overrides)
    return payload


def _sample_report(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "shift_id": "ns-1",
        "is_unread": True,
        "ended_at": "2026-12-27T05:12:00Z",
        "stop_reason": "Free disk space fell to 4.8 GB, minimum is 5.0 GB.",
        "ready": [
            {
                "task_id": "nt-1",
                "session_id": "s-1",
                "title": "Fix CSV header wrap",
                "proof": "+18 -4, 14 checks passed, no clash",
            },
        ],
        "needs_you": [
            {
                "task_id": "nt-3",
                "session_id": "s-3",
                "title": "Handle empty invoice",
                "question": "Which value for empty tax?",
                "why": "question",
            },
        ],
        "not_done": [
            {
                "task_id": "nt-4",
                "session_id": None,
                "title": "Rename fee column",
                "reason": "Free disk space fell to 4.8 GB, minimum is 5.0 GB.",
            },
        ],
        "cost": {
            "duration_seconds": 6480,
            "local_tasks": 2,
            "estimated_usd": 0.42,
            "by_agent": [
                {"agent_id": "codex", "tasks": 1, "estimated_usd": 0.42},
            ],
        },
    }
    payload.update(overrides)
    return payload


def _sample_suggestion(suggestion_id: str = "sg-1", **overrides: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "id": suggestion_id,
        "source": "correction",
        "project_path": "/work/harbor-api",
        "fingerprint": "fp-1",
        "target": "agents_md",
        "target_file": "AGENTS.md",
        "current_hash": "sha-existing",
        "sentence": "Use our own Button component for actions.",
        "draft_content": "Use our own Button component for actions.",
        "diff_preview": "@@ -1 +1,2 @@\n # Rules\n+Use our own Button component for actions.\n",
        "evidence": {
            "sessions": ["s-1", "s-2", "s-3"],
            "sources": [
                {"session_id": "s-1", "title": "Add export dialog", "at": "2026-12-21T12:00:00Z", "kind": "message"},
                {"session_id": "s-2", "title": "Checkout fix", "at": "2026-12-23T12:00:00Z", "kind": "message"},
                {"session_id": "s-3", "title": "Settings", "at": "2026-12-25T12:00:00Z", "kind": "line_comment"},
            ],
        },
        "status": "pending",
    }
    item.update(overrides)
    return item


def test_help_and_argument_validation() -> None:
    assert hyg_words.HELP_WITH_NIGHT in HELP
    assert hyg_words.HELP_WITH_RULES in HELP
    assert "hyg rules suggest" in hyg_words.HELP_WITH_RULES
    for line in HELP.splitlines():
        assert len(line) <= 80, line

    name, _, action = read(["night"])
    assert name == "night" and action is night.night
    name, _, action = read(["week"])
    assert name == "week" and action is week.week
    name, _, action = read(["rules", "suggest"])
    assert name == "rules" and action is rules.rules

    read(["night", "add", "fix", "wrap", "-a", "mac", "--mode", "agent", "--source", "issue", "--ref", "harbor-api#4", "--title", "Wrap"])
    read(["night", "rm", "nt-1"])
    read(["night", "reorder", "nt-2", "nt-1"])
    read(["night", "settings", "--morning", "6", "--disk-floor", "8.5", "--only-when-idle"])
    read(["night", "settings", "--anytime"])
    read(["night", "start", "--json"])
    read(["night", "pause"])
    read(["night", "stop"])
    read(["night", "report", "ns-1", "--seen", "--json"])
    read(["week", "--days", "14", "--items", "in_main", "--limit", "25", "--offset", "50", "--json"])
    read(["rules", "suggest", "--accept", "sg-1", "--json"])
    read(["rules", "suggest", "--later", "sg-1"])
    read(["rules", "suggest", "--never", "sg-1"])

    for bad in (
        ["night", "unknown"],
        ["night", "plan", "extra"],
        ["night", "start", "extra"],
        ["night", "add"],
        ["night", "add", "   "],
        ["night", "rm"],
        ["night", "rm", "nt-1", "nt-2"],
        ["night", "rm", "../escape"],
        ["night", "reorder"],
        ["night", "reorder", "nt-1", "nt-1"],
        ["night", "reorder", "a/b"],
        ["night", "settings", "--morning", "24"],
        ["night", "settings", "--morning", "-1"],
        ["night", "settings", "--disk-floor", "0.5"],
        ["night", "settings", "--disk-floor", "101"],
        ["night", "settings", "--disk-floor", "nan"],
        ["night", "settings", "--disk-floor", "inf"],
        ["night", "settings", "--only-when-idle", "--anytime"],
        ["night", "report", "ns-1", "ns-2"],
        ["night", "report", ".."],
        ["night", "status", "--mode", "agent"],
        ["night", "plan", "--morning", "7"],
        ["night", "status", "--seen"],
        ["week", "extra"],
        ["week", "--days", "0"],
        ["week", "--days", "366"],
        ["week", "--limit", "10"],
        ["week", "--offset", "5"],
        ["week", "--items", "   "],
        ["week", "--items", "in_main", "--limit", "201"],
        ["week", "--items", "in_main", "--offset", "-1"],
        ["rules", "suggest", "extra"],
        ["rules", "suggest", "--accept", "sg-1", "--later", "sg-1"],
        ["rules", "suggest", "--accept", "../bad"],
        ["rules", "suggest", "--never", ""],
        ["rules", "list", "--accept", "sg-1"],
        ["rules", "suggest", "--limit", "10"],
    ):
        with pytest.raises(HygProblem, match="."):
            read(bad)

    assert main(["night", "unknown"]) == 2
    assert main(["week", "--days", "0"]) == 2
    assert main(["rules", "suggest", "--accept", "a", "--never", "b"]) == 2


def test_night_status_plan_add_rm_reorder_settings(tmp_path: Path) -> None:
    empty_status = {
        "shift": None,
        "power": {"summary": "Disk space 42.1 GB free (floor 5.0 GB), plugged in, cool, idle 12 min"},
        "settings": {"morning_hour": 7, "disk_floor_gb": 5.0, "only_when_idle": False},
        "disk_paused": False,
        "queued_count": 0,
        "tasks": [],
        "last_report": None,
    }
    code, out, err = _run_hyg(lambda req: httpx.Response(200, json=empty_status), ["night"])
    assert code == 0 and err == ""
    assert words.NIGHT_NO_TASKS in out

    spoofed = _sample_status(
        disk_paused=True,
        tasks=[
            {
                "id": "nt-1",
                "project": "/work/harbor-api",
                "title": "Fix\x1b[31m\u202e\nSpoof",
                "state": "waiting",
                "defer_reason": "Wait\u202e\nLine",
            }
        ],
    )
    code, out, _ = _run_hyg(lambda req: httpx.Response(200, json=spoofed), ["night"])
    assert code == 0
    assert words.NIGHT_DISK_FULL_PAUSE in out
    assert "Last night: 2 ready, 1 needs you, 1 not done" in out
    assert "about $0.42" in out
    assert hyg_words.NIGHT_UNREAD in out
    assert "\x1b" not in out and "\u202e" not in out
    assert "\\u202e" in out and "\\u000aSpoof" in out and "\\u000aLine" in out

    code, out, err = _run_hyg(lambda req: httpx.Response(200, json=spoofed), ["night", "--json"])
    assert code == 0 and err == ""
    assert json.loads(out)["queued_count"] == 2

    plan = _sample_plan()
    code, out, _ = _run_hyg(lambda req: httpx.Response(200, json=plan), ["night", "plan"])
    assert code == 0
    assert hyg_words.NIGHT_PLAN_HEADING in out
    assert "Fix CSV header wrap" in out
    assert "confirm/workspace/auto-approve" in out
    assert "Won’t touch:" in out and "Merges into main" in out

    # Missing agent_name still resolves known agent IDs via _agent_label.
    fallback_plan = _sample_plan(
        items=[
            {
                "id": "nt-1",
                "position": 1,
                "project": "/work/harbor-api",
                "title": "Local fix",
                "assigned_agent": "local",
                "fit": "fits",
                "reason": "Free on this Mac",
            },
            {
                "id": "nt-2",
                "position": 2,
                "project": "/work/billing",
                "title": "Claude fix",
                "assigned_agent": "claude",
                "fit": "fits",
                "reason": "Fits, 71% left",
            },
        ]
    )
    code, out, _ = _run_hyg(lambda req: httpx.Response(200, json=fallback_plan), ["night", "plan"])
    assert code == 0 and "Model on this computer" in out and "Claude Code" in out

    sent: list[tuple[str, str, Any]] = []

    def mutate_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        sent.append((request.method, request.url.path, body))
        if request.url.path == "/api/night/tasks" and request.method == "POST":
            return httpx.Response(200, json={"id": "nt-9", "title": "Fix header wrap"})
        if request.url.path == "/api/night/tasks/nt-9" and request.method == "DELETE":
            return httpx.Response(200, json={"deleted": True, "id": "nt-9"})
        if request.url.path == "/api/night/plan/reorder":
            return httpx.Response(200, json=plan)
        if request.url.path == "/api/night" and request.method == "GET":
            return httpx.Response(200, json=_sample_status())
        if request.url.path == "/api/night/settings" and request.method == "PATCH":
            return httpx.Response(
                200,
                json={"shift_id": "ns-1", "morning_hour": 6, "disk_floor_gb": 8.5, "only_when_idle": True},
            )
        return httpx.Response(404, json={"detail": "Not Found"})

    code, out, _ = _run_hyg(
        mutate_handler,
        [
            "night",
            "add",
            "-C",
            str(tmp_path),
            "-a",
            "mac",
            "--mode",
            "plan",
            "--source",
            "issue",
            "--ref",
            "harbor-api#12",
            "--title",
            "Fix header wrap",
            "fix",
            "the",
            "wrap",
        ],
    )
    assert code == 0
    assert sent[-1] == (
        "POST",
        "/api/night/tasks",
        {
            "project": str(tmp_path.resolve()),
            "prompt": "fix the wrap",
            "source": "issue",
            "agent_mode": "plan",
            "source_ref": "harbor-api#12",
            "title": "Fix header wrap",
            "preferred_agent": "local",
        },
    )
    assert "nt-9" in out

    code, out, _ = _run_hyg(mutate_handler, ["night", "rm", "nt-9", "--yes"])
    assert code == 0
    assert sent[-1] == ("DELETE", "/api/night/tasks/nt-9", None)
    assert hyg_words.night_task_removed("nt-9") in out

    code, _, _ = _run_hyg(mutate_handler, ["night", "reorder", "nt-2", "nt-1"])
    assert code == 0
    assert sent[-1] == ("POST", "/api/night/plan/reorder", {"ids": ["nt-2", "nt-1"]})

    code, out, _ = _run_hyg(mutate_handler, ["night", "settings", "--json"])
    assert code == 0
    assert json.loads(out)["morning_hour"] == 7

    code, out, _ = _run_hyg(
        mutate_handler,
        ["night", "settings", "--morning", "6", "--disk-floor", "8.5", "--only-when-idle"],
    )
    assert code == 0
    assert sent[-1] == (
        "PATCH",
        "/api/night/settings",
        {"morning_hour": 6, "disk_floor_gb": 8.5, "only_when_idle": True},
    )
    assert hyg_words.NIGHT_SETTINGS_SAVED in out
    assert "minimum free disk space 8.5 GB" in out and "only when idle" in out

    # Non-tenth disk floors keep exact precision instead of rounding to 5 GB.
    code, out, _ = _run_hyg(
        lambda req: httpx.Response(
            200,
            json={"settings": {"morning_hour": 7, "disk_floor_gb": 4.96, "only_when_idle": False}},
        ),
        ["night", "settings"],
    )
    assert code == 0 and "minimum free disk space 4.96 GB" in out and "minimum free disk space 5 GB" not in out

    # Partial/empty settings omit missing fields instead of printing 12:00 AM or 0 GB.
    code, out, _ = _run_hyg(
        lambda req: httpx.Response(200, json={"settings": {}}),
        ["night", "settings"],
    )
    assert code == 0 and out == ""
    code, out, _ = _run_hyg(
        lambda req: httpx.Response(200, json={}),
        ["night", "settings", "--anytime"],
    )
    assert code == 0 and hyg_words.NIGHT_SETTINGS_SAVED in out
    assert "12:00 AM" not in out and "00:00" not in out and "0 GB" not in out

    code, _, _ = _run_hyg(mutate_handler, ["night", "settings", "--anytime"])
    assert code == 0
    assert sent[-1][2] == {"only_when_idle": False}


def test_night_start_tty_confirm_and_gates() -> None:
    sent: list[tuple[str, str, Any]] = []
    plan = _sample_plan()
    status = _sample_status()

    def make_handler(
        *,
        plan_obj: dict[str, Any] = plan,
        status_obj: dict[str, Any] = status,
        start_response: httpx.Response | None = None,
    ) -> Any:
        def _handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content) if request.content else None
            sent.append((request.method, request.url.path, body))
            if request.url.path == "/api/night/plan":
                return httpx.Response(200, json=plan_obj)
            if request.url.path == "/api/night":
                return httpx.Response(200, json=status_obj)
            if request.url.path == "/api/night/start":
                return start_response or httpx.Response(
                    200,
                    json={"status": "starting", "shift_id": "ns-1", "plan_hash": plan_obj.get("plan_hash")},
                )
            return httpx.Response(404, json={"detail": "Not Found"})

        return _handler

    # Non-TTY refuses before POST /api/night/start, including with --json.
    with pytest.raises(NotConfirmed, match="terminal"):
        _run_hyg(make_handler(), ["night", "start"], keyboard=None)
    assert all(path != "/api/night/start" for _, path, _ in sent)

    sent.clear()
    with pytest.raises(NotConfirmed, match="terminal"):
        _run_hyg(make_handler(), ["night", "start", "--json"], keyboard=None)
    assert all(path != "/api/night/start" for _, path, _ in sent)

    # Declining cancels with exit 1 and clean stdout under --json.
    sent.clear()
    code, out, err = _run_hyg(
        make_handler(),
        ["night", "start", "--json"],
        keyboard=_FakeKeyboard(keys=["n"]),
    )
    assert code == 1 and out == ""
    assert hyg_words.NIGHT_NOTHING_CHANGED in err
    assert "Won’t touch:" in err
    assert "confirm/workspace/auto-approve" in err
    assert all(path != "/api/night/start" for _, path, _ in sent)

    # EOF during confirmation also cancels with exit 1 and no POST.
    sent.clear()
    code, out, err = _run_hyg(
        make_handler(),
        ["night", "start"],
        keyboard=_FakeKeyboard(keys=[]),
    )
    assert code == 1 and out == "" and hyg_words.NIGHT_NOTHING_CHANGED in err
    assert all(path != "/api/night/start" for _, path, _ in sent)

    # Accepting sends plan_hash and writes clean JSON to stdout under --json.
    sent.clear()
    kb = _FakeKeyboard(keys=["y"])
    code, out, err = _run_hyg(make_handler(), ["night", "start", "--json"], keyboard=kb)
    assert code == 0 and kb.allowed_history == ["yn\r\n"]
    assert sent[-1] == ("POST", "/api/night/start", {"plan_hash": "c3f8a1"})
    assert "Never merges or pushes." in err
    assert json.loads(out)["status"] == "starting"

    # Pre-confirm gates fail closed without prompting or starting.
    blocked_cases = [
        (_sample_plan(plan_hash=""), status, words.NIGHT_PLAN_CHANGED),
        (_sample_plan(items=[], fits_count=0, waits_count=0), _sample_status(tasks=[]), words.NIGHT_NO_TASKS),
        (plan, _sample_status(shift={"id": "ns-1", "state": "working"}), words.NIGHT_ALREADY_RUNNING),
        (plan, _sample_status(disk_paused=True, power=None), words.NIGHT_DISK_FULL_PAUSE),
        (
            plan,
            _sample_status(
                disk_paused=True,
                power={
                    "can_start": False,
                    "can_start_local": False,
                    "disk_low_path": "/work/harbor-api",
                    "reason": "Free disk space fell to 4.8 GB, minimum is 5.0 GB.",
                },
            ),
            "Free disk space fell to 4.8 GB, minimum is 5.0 GB.",
        ),
        (
            plan,
            _sample_status(
                power={"can_start": False, "can_start_local": False, "reason": "Mac unplugged, battery at 72%."}
            ),
            "Mac unplugged, battery at 72%.",
        ),
        (
            _sample_plan(
                fits_count=0,
                waits_count=1,
                items=[{"id": "nt-2", "position": 1, "project": "/work/a", "title": "T", "fit": "waits", "reason": "Codex limit resets Monday"}],
            ),
            status,
            "Codex limit resets Monday",
        ),
        (
            plan,
            _sample_status(
                power={
                    "can_start": True,
                    "can_start_local": False,
                    "reason": words.NIGHT_THERMAL_SERIOUS,
                }
            ),
            words.NIGHT_LOW_MEMORY,
        ),
    ]
    for bad_plan, bad_status, message in blocked_cases:
        sent.clear()
        with pytest.raises(HygProblem, match=message):
            _run_hyg(
                make_handler(plan_obj=bad_plan, status_obj=bad_status),
                ["night", "start"],
                keyboard=_FakeKeyboard(keys=["y"]),
            )
        assert all(path != "/api/night/start" for _, path, _ in sent)

    # Recovered disk_paused state (can_start=True, disk_low_path=None) proceeds to POST /api/night/start.
    sent.clear()
    code, out, _ = _run_hyg(
        make_handler(status_obj=_sample_status(disk_paused=True)),
        ["night", "start"],
        keyboard=_FakeKeyboard(keys=["y"]),
    )
    assert code == 0 and sent[-1] == ("POST", "/api/night/start", {"plan_hash": "c3f8a1"})
    assert hyg_words.night_started(1) in out

    # Recoverable paused shift can resume even when no queued plan items remain.
    sent.clear()
    resumable_status = _sample_status(
        shift={"id": "ns-1", "state": "paused"},
        tasks=[{"id": "nt-1", "project": "/work/harbor-api", "title": "Resume me", "state": "running"}],
    )
    code, out, err = _run_hyg(
        make_handler(plan_obj=_sample_plan(items=[], fits_count=0, waits_count=0), status_obj=resumable_status),
        ["night", "start"],
        keyboard=_FakeKeyboard(keys=["y"]),
    )
    assert code == 0 and "Resume night shift" in err
    assert sent[-1] == ("POST", "/api/night/start", {"plan_hash": "c3f8a1"})
    assert hyg_words.night_started(1) in out

    # Stale plan 409 from server surfaces message and raises HygProblem (exit 1).
    with pytest.raises(HygProblem, match=words.NIGHT_PLAN_CHANGED):
        _run_hyg(
            make_handler(start_response=httpx.Response(409, json={"detail": words.NIGHT_PLAN_CHANGED})),
            ["night", "start"],
            keyboard=_FakeKeyboard(keys=["y"]),
        )


def test_night_pause_stop_report_and_old_helper() -> None:
    sent: list[tuple[str, str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        sent.append((request.method, str(request.url), body))
        if request.url.path == "/api/night/pause":
            return httpx.Response(200, json={"status": "paused"})
        if request.url.path == "/api/night/stop":
            return httpx.Response(200, json={"status": "stopping"})
        if request.url.path == "/api/night/report":
            return httpx.Response(200, json=_sample_report())
        if request.url.path == "/api/night/report/seen":
            return httpx.Response(200, json={"seen": True, "shift_id": body.get("shift_id")})
        return httpx.Response(404, json={"detail": "Not Found"})

    code, out, _ = _run_hyg(handler, ["night", "pause"], keyboard=None)
    assert code == 0 and hyg_words.NIGHT_SHIFT_PAUSED in out

    with pytest.raises(NotConfirmed, match="terminal"):
        _run_hyg(handler, ["night", "stop"], keyboard=None)
    assert not any("/stop" in url for _, url, _ in sent)
    code, out, _ = _run_hyg(handler, ["night", "stop", "--yes"], keyboard=None)
    assert code == 0 and hyg_words.NIGHT_SHIFT_STOPPING in out

    sent.clear()
    code, out, err = _run_hyg(handler, ["night", "report"])
    assert code == 0 and err == ""
    assert "1 ready, 1 needs you, 1 not done" in out
    assert "Fix CSV header wrap" in out and "+18 -4, 14 checks passed, no clash" in out
    assert "Handle empty invoice" in out and "Which value for empty tax?" in out
    assert "Rename fee column" in out and "Free disk space fell to 4.8 GB, minimum is 5.0 GB." in out
    assert "Model on this computer, 2 tasks, $0" in out
    assert "Codex, 1 task, about $0.42" in out
    assert "Total time 1 h 48 min" in out
    assert all("/seen" not in url for _, url, _ in sent)

    sent.clear()
    code, out, err = _run_hyg(handler, ["night", "report", "ns-1", "--seen", "--json"])
    assert code == 0 and err == ""
    assert "shift_id=ns-1" in sent[0][1]
    assert sent[1][2] == {"shift_id": "ns-1"}
    assert json.loads(out)["is_unread"] is False

    # Non-True /seen responses (False, missing key, string, non-dict) exit 1 and keep is_unread.
    for bad_seen in ({"seen": False, "shift_id": None}, {}, {"seen": "false"}, None):
        def unseen_handler(request: httpx.Request, reply: Any = bad_seen) -> httpx.Response:
            if request.url.path == "/api/night/report":
                return httpx.Response(200, json=_sample_report(is_unread=True))
            return httpx.Response(200, json=reply)

        code, out, err = _run_hyg(unseen_handler, ["night", "report", "--seen", "--json"])
        assert code == 1 and json.loads(out)["is_unread"] is True
        assert hyg_words.NIGHT_REPORT_NOT_MARKED_SEEN in err

    # 404 report never calls /seen.
    sent.clear()

    def missing_report(request: httpx.Request) -> httpx.Response:
        sent.append((request.method, request.url.path, None))
        return httpx.Response(404, json={"detail": words.NIGHT_NO_REPORT})

    with pytest.raises(HygProblem, match=words.NIGHT_NO_REPORT):
        _run_hyg(missing_report, ["night", "report", "--seen"])
    assert [path for _, path, _ in sent] == ["/api/night/report"]

    # Older helper 404 maps to the Night shift and Week update message.
    with pytest.raises(HygProblem, match=hyg_words.NIGHT_UPDATE_MAC):
        _run_hyg(lambda req: httpx.Response(404, json={"detail": "Not Found"}), ["night"])


def test_week_report_and_items(tmp_path: Path) -> None:
    empty_week = {
        "days": 7,
        "project": None,
        "is_empty": True,
        "empty_line": "No finished work in the last 7 days.",
    }
    code, out, err = _run_hyg(lambda req: httpx.Response(200, json=empty_week), ["week"])
    assert code == 0 and err == ""
    assert "No finished work in the last 7 days." in out

    seen_urls: list[str] = []
    populated = {
        "days": 7,
        "project": str(tmp_path.resolve()),
        "is_empty": False,
        "headings": {
            "in_main": "In main",
            "waiting": "Waiting",
            "caught": "Caught by checks",
            "rework": "Rework by agent",
            "spend": "Spent",
        },
        "in_main": {"line": "12 sessions reached main, 410 lines verified"},
        "waiting": {
            "for_you_line": "Sessions waited 3 h 10 min for you, mostly for `npm test`. Always allow it in harbor-api?",
            "for_agents_line": "You waited 2 h 4 min for agents, 11 min median",
        },
        "caught": {
            "checks": [{"line": "pytest caught 5 failures in 4 sessions"}],
            "guards": [{"line": "1 test removal stopped"}],
        },
        "rework": {"agents": [{"line": "Codex: 7 in main, 2 needed fixes, 1 undone"}]},
        "spend": {
            "agents": [
                {"line": "Claude Code: 1.1M read, 82% cached, about $12.40"},
                {"line": "This Mac: 540K read, $0"},
            ]
        },
    }

    def week_handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        if request.url.path == "/api/week/items":
            return httpx.Response(
                200,
                json={
                    "metric": "in_main",
                    "total": 2,
                    "limit": 1,
                    "offset": 0,
                    "items": [
                        {
                            "session_id": "abcd1234",
                            "title": "Fix\x1b[31m\u202e\nWrap",
                            "deleted": False,
                            "project": "/work/harbor-api",
                            "agent_name": "Codex",
                            "detail": "18 lines verified",
                            "last_at": "2026-12-26T15:00:00Z",
                        }
                    ],
                },
            )
        return httpx.Response(200, json=populated)

    code, out, err = _run_hyg(week_handler, ["week", "--days", "7", "-C", str(tmp_path)])
    assert code == 0 and err == ""
    assert "path=" in seen_urls[0] and "days=7" in seen_urls[0]
    for expected in (
        "In main",
        "12 sessions reached main, 410 lines verified",
        "Waiting",
        "Sessions waited 3 h 10 min for you, mostly for `npm test`. Always allow it in harbor-api?",
        "You waited 2 h 4 min for agents, 11 min median",
        "Caught by checks",
        "pytest caught 5 failures in 4 sessions",
        "1 test removal stopped",
        "Rework by agent",
        "Codex: 7 in main, 2 needed fixes, 1 undone",
        "Spent",
        "Claude Code: 1.1M read, 82% cached, about $12.40",
        "This Mac: 540K read, $0",
    ):
        assert expected in out

    # Default omits path query parameter.
    seen_urls.clear()
    code, out, _ = _run_hyg(week_handler, ["week", "--json"])
    assert code == 0 and "path=" not in seen_urls[0]
    assert json.loads(out)["in_main"]["line"] == populated["in_main"]["line"]

    # Drill-down items with pagination and sanitization.
    seen_urls.clear()
    code, out, _ = _run_hyg(week_handler, ["week", "--items", "in_main", "--limit", "1", "--offset", "0"])
    assert code == 0
    assert "metric=in_main" in seen_urls[0] and "limit=1" in seen_urls[0] and "offset=0" in seen_urls[0]
    assert "abcd" in out and "18 lines verified" in out
    assert "Showing 1 of 2. Next page: --offset 1" in out
    assert "\x1b" not in out and "\u202e" not in out and "\\u202e" in out and "\\u000aWrap" in out

    # Older helper 404 maps to Night shift and Week update message.
    with pytest.raises(HygProblem, match=hyg_words.NIGHT_UPDATE_MAC):
        _run_hyg(lambda req: httpx.Response(404, json={"detail": "Not Found"}), ["week"])


def test_rules_suggest_list_accept_later_and_never(tmp_path: Path) -> None:
    sent: list[tuple[str, str, Any]] = []

    def make_handler(
        suggestions: list[dict[str, Any]],
        *,
        accept_response: dict[str, Any] | None = None,
        accept_status: int = 200,
    ) -> Any:
        def _handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content) if request.content else None
            sent.append((request.method, str(request.url), body))
            if request.url.path == "/api/rules/suggestions" and request.method == "GET":
                return httpx.Response(200, json={"suggestions": suggestions})
            if request.url.path.endswith("/accept"):
                return httpx.Response(
                    accept_status,
                    json=accept_response
                    or {"suggestion": suggestions[0], "target_file": "AGENTS.md", "sha256": "sha-new"},
                )
            if request.url.path.endswith("/snooze"):
                return httpx.Response(200, json={"suggestion": {**suggestions[0], "status": "snoozed"}})
            if request.url.path.endswith("/never"):
                return httpx.Response(
                    200,
                    json={"suggestion": {**suggestions[0], "status": "dismissed"}, "fingerprint": "fp-1"},
                )
            return httpx.Response(404, json={"detail": "Not Found"})

        return _handler

    # Empty list.
    code, out, err = _run_hyg(make_handler([]), ["rules", "suggest"])
    assert code == 0 and err == ""
    assert hyg_words.RULES_SUGGESTIONS_EMPTY in out

    # Populated list renders sources, diff, hints, and sanitizes control chars.
    offer = _sample_suggestion(sentence="Use Button\x1b[31m\u202e\nNow")
    code, out, err = _run_hyg(make_handler([offer]), ["rules", "suggest", "-C", str(tmp_path)])
    assert code == 0 and err == ""
    assert "path=" in sent[-1][1]
    assert "Suggested rule for harbor-api" in out
    assert "Add to AGENTS.md:" in out
    # At noon UTC it is already tomorrow in Auckland.
    first, second, third = (datetime(2026, 12, day, 12, tzinfo=UTC).astimezone().day for day in (21, 23, 25))
    assert f"Add export dialog (Dec {first}), Checkout fix (Dec {second}), Settings (Dec {third})" in out
    assert "+Use our own Button component for actions." in out
    assert "hyg rules suggest --accept sg-1" in out
    assert "\x1b" not in out and "\u202e" not in out and "\\u202e" in out and "\\u000aNow" in out

    # Missing suggestion ID fails closed before prompting.
    sent.clear()
    with pytest.raises(HygProblem, match=hyg_words.rule_suggestion_not_found("missing")):
        _run_hyg(
            make_handler([_sample_suggestion()]),
            ["rules", "suggest", "--accept", "missing"],
            keyboard=_FakeKeyboard(keys=["y"]),
        )
    assert len(sent) == 1

    # Missing current_hash key fails closed before prompting.
    sent.clear()
    no_hash = _sample_suggestion()
    del no_hash["current_hash"]
    with pytest.raises(HygProblem, match=words.RULE_TARGET_CHANGED):
        _run_hyg(
            make_handler([no_hash]),
            ["rules", "suggest", "--accept", "sg-1"],
            keyboard=_FakeKeyboard(keys=["y"]),
        )
    assert len(sent) == 1

    # Non-TTY refuses --accept before POST, including with --json.
    sent.clear()
    with pytest.raises(NotConfirmed, match="terminal"):
        _run_hyg(make_handler([_sample_suggestion()]), ["rules", "suggest", "--accept", "sg-1"], keyboard=None)
    assert len(sent) == 1

    sent.clear()
    with pytest.raises(NotConfirmed, match="terminal"):
        _run_hyg(make_handler([_sample_suggestion()]), ["rules", "suggest", "--accept", "sg-1", "--json"], keyboard=None)
    assert len(sent) == 1

    # Declining --accept exits 1 with clean stdout under --json.
    sent.clear()
    code, out, err = _run_hyg(
        make_handler([_sample_suggestion()]),
        ["rules", "suggest", "--accept", "sg-1", "--json"],
        keyboard=_FakeKeyboard(keys=["n"]),
    )
    assert code == 1 and out == "" and hyg_words.RULES_NOTHING_CHANGED in err
    assert "+Use our own Button component for actions." in err
    assert len(sent) == 1

    # EOF during --accept confirmation also exits 1 without posting.
    sent.clear()
    code, out, err = _run_hyg(
        make_handler([_sample_suggestion()]),
        ["rules", "suggest", "--accept", "sg-1"],
        keyboard=_FakeKeyboard(keys=[]),
    )
    assert code == 1 and out == "" and hyg_words.RULES_NOTHING_CHANGED in err
    assert len(sent) == 1

    # Accepting existing file sends expected_hash from current_hash.
    sent.clear()
    kb = _FakeKeyboard(keys=["y"])
    code, out, err = _run_hyg(
        make_handler([_sample_suggestion(current_hash="sha-existing")]),
        ["rules", "suggest", "--accept", "sg-1"],
        keyboard=kb,
    )
    assert code == 0 and kb.allowed_history == ["yn\r\n"]
    assert sent[1][2] == {"confirm": True, "expected_hash": "sha-existing"}
    assert "Added to AGENTS.md" in out

    # Accepting a brand-new file explicitly includes expected_hash: None.
    sent.clear()
    code, out, _ = _run_hyg(
        make_handler([_sample_suggestion(current_hash=None)]),
        ["rules", "suggest", "--accept", "sg-1", "--json"],
        keyboard=_FakeKeyboard(keys=["y"]),
    )
    assert code == 0
    assert "expected_hash" in sent[1][2] and sent[1][2]["expected_hash"] is None
    assert json.loads(out)["target_file"] == "AGENTS.md"

    # Rule suggestion returning webhook_secret writes secret to stderr in text mode.
    rule_offer = _sample_suggestion(target="rule", target_file=".hypergravity/rules/my-rule.toml")
    code, out, err = _run_hyg(
        make_handler(
            [rule_offer],
            accept_response={
                "suggestion": rule_offer,
                "rule": {"id": "my-rule", "name": "My rule"},
                "webhook_secret": "wh_once_999",
            },
        ),
        ["rules", "suggest", "--accept", "sg-1"],
        keyboard=_FakeKeyboard(keys=["y"]),
    )
    assert code == 0
    assert "Saved rule “My rule” (my-rule)" in out
    assert "wh_once_999" not in out
    assert f"{hyg_words.RULES_WEBHOOK_SECRET_ONCE}\nwh_once_999" in err

    # Server 422 / 409 propagate cleanly.
    with pytest.raises(HygProblem, match=words.RULE_SECRET_FOUND):
        _run_hyg(
            make_handler([_sample_suggestion()], accept_status=422, accept_response={"detail": words.RULE_SECRET_FOUND}),
            ["rules", "suggest", "--accept", "sg-1"],
            keyboard=_FakeKeyboard(keys=["y"]),
        )

    # --later and --never work without a TTY.
    sent.clear()
    code, out, _ = _run_hyg(
        make_handler([_sample_suggestion()]),
        ["rules", "suggest", "--later", "sg-1"],
        keyboard=None,
    )
    assert code == 0 and sent[0][1].endswith("/api/rules/suggestions/sg-1/snooze")
    assert hyg_words.RULES_SUGGEST_SNOOZED in out

    sent.clear()
    code, out, _ = _run_hyg(
        make_handler([_sample_suggestion()]),
        ["rules", "suggest", "--never", "sg-1", "--json"],
        keyboard=None,
    )
    assert code == 0 and sent[0][1].endswith("/api/rules/suggestions/sg-1/never")
    assert sent[0][2] == {"reason": "never"}
    assert json.loads(out)["fingerprint"] == "fp-1"

    # --later and --never honor -C by checking scoped suggestions before posting.
    for flag in ("--later", "--never"):
        sent.clear()
        with pytest.raises(HygProblem, match=hyg_words.rule_suggestion_not_found("sg-1")):
            _run_hyg(
                make_handler([_sample_suggestion("sg-other")]),
                ["rules", "suggest", flag, "sg-1", "-C", str(tmp_path)],
                keyboard=None,
            )
        assert len(sent) == 1 and sent[0][0] == "GET" and "path=" in sent[0][1]

        sent.clear()
        code, _, _ = _run_hyg(
            make_handler([_sample_suggestion("sg-1")]),
            ["rules", "suggest", flag, "sg-1", "-C", str(tmp_path)],
            keyboard=None,
        )
        assert code == 0 and len(sent) == 2 and sent[0][0] == "GET" and "path=" in sent[0][1]

    # Older helper 404 maps to the Rules update message.
    with pytest.raises(HygProblem, match=hyg_words.RULES_UPDATE_MAC):
        _run_hyg(lambda req: httpx.Response(404, json={"detail": "Not Found"}), ["rules", "suggest"])
