"""Tests for `hyg decisions` against mock transports, FastAPI, and the CLI entrypoint."""

from __future__ import annotations

import asyncio
import io
import json
import subprocess
import sys
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from typing import Any

import httpx
import pytest
from support.shell import needed
# Import main before helpers that pull in git_work to avoid the git_work/agents import cycle.
from hypergravity_server.main import create_app
from office import make_repo, own_surroundings  # noqa: F401

from hypergravity_server import words
from hypergravity_server.config import ServerConfig
from hypergravity_server.db import Database, utc_now
from hypergravity_server.hyg import decisions
from hypergravity_server.hyg import words as hyg_words
from hypergravity_server.hyg.__main__ import HELP, read
from hypergravity_server.hyg.commands import Desk
from hypergravity_server.hyg.mac import HygProblem, Mac
from hypergravity_server.hyg.screen import Screen
from hypergravity_server.lmstudio import LMStudioClient
from hypergravity_server.models import ApprovalRequest, UserQuestion

KEY = "test-key-of-some-length"


class _FakeKeyboard:
    def __init__(self, *, keys: list[str] | None = None, lines: list[str] | None = None) -> None:
        self._keys = list(keys or ())
        self._lines = list(lines or ())
        self.allowed_history: list[str] = []
        self.wait_history: list[float | None] = []

    async def key(self, allowed: str, *, wait: float | None = None) -> str:
        self.allowed_history.append(allowed)
        self.wait_history.append(wait)
        if not self._keys:
            raise EOFError
        pressed = self._keys.pop(0)
        assert pressed in allowed, f"{pressed!r} not in allowed {allowed!r}"
        return pressed

    async def line(self, *, or_empty: bool = False) -> str:
        if not self._lines:
            raise EOFError
        return self._lines.pop(0)


def _run_decisions(
    handler: Any,
    *argv: str,
    keyboard: _FakeKeyboard | None = None,
) -> tuple[int, str, str]:
    _, args, action = read(["decisions", *argv])
    out, err = io.StringIO(), io.StringIO()
    screen = Screen(out=out, err=err)

    async def go() -> int:
        client = httpx.AsyncClient(base_url="http://127.0.0.1", transport=httpx.MockTransport(handler))
        async with Mac("http://127.0.0.1", "tok", client=client) as mac:
            return await action(Desk(mac, screen, keyboard, args))  # type: ignore[arg-type]

    code = asyncio.run(go())
    return code, out.getvalue(), err.getvalue()


def _safe_approval(sid: str = "s-safe", aid: str = "a-1", **overrides: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "session_id": sid,
        "title": "Rate limits",
        "project": "harbor-api",
        "why": "approval",
        "line": "Waiting to run `pytest -q`",
        "asks": {"kind": "approval", "id": aid, "at_stake": False, "fits_banner": True},
        "can_decide": True,
        "must_read_reason": None,
        "proof": {
            "kind": "command",
            "text": "pytest -q",
            "note": words.DECISION_SANDBOX_NOTE,
            "images": [],
        },
        "actions": [
            {"do": "allow", "title": words.ALLOW, "irreversible": False, "quiet": False},
            {"do": "refuse", "title": words.REFUSE, "irreversible": False, "quiet": True},
            {"do": "always_allow", "title": words.ALWAYS_ALLOW, "irreversible": True, "quiet": True},
        ],
    }
    item.update(overrides)
    return item


def _rule_step(
    rule_id: str = "r-1",
    step_run_id: str = "sr-1",
    payload_sha256: str = "deadbeef",
    **overrides: Any,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "title": "Run local check",
        "project": "harbor-api",
        "why": "rule_step",
        "line": "Waiting to run checks in copy",
        "can_decide": True,
        "must_read_reason": None,
        "proof": {"kind": "rule_step", "text": "pytest -q", "note": None, "images": []},
        "actions": [
            {"do": "allow", "title": words.ALLOW, "irreversible": False, "quiet": False},
            {"do": "deny", "title": words.REFUSE, "irreversible": False, "quiet": True},
        ],
        "rule_id": rule_id,
        "step_run_id": step_run_id,
        "payload_sha256": payload_sha256,
        "effect": "local_copy",
        "is_uncertain": False,
    }
    item.update(overrides)
    return item


def test_help_and_argument_parsing() -> None:
    assert hyg_words.HELP_DECISIONS in HELP
    for line in HELP.splitlines():
        assert len(line) <= 80, line
    name, args, action = read(["decisions"])
    assert name == "decisions"
    assert args.json is False
    assert action is decisions.decisions
    _, json_args, _ = read(["decisions", "--json"])
    assert json_args.json is True
    with pytest.raises(HygProblem):
        read(["decisions", "--unknown"])


def test_empty_and_json_exit_codes() -> None:
    def empty_handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET" and request.url.path == "/api/decisions"
        return httpx.Response(200, json={"count": 0, "estimated_seconds": 0, "items": []})

    code, out, err = _run_decisions(empty_handler)
    assert code == 0 and out.strip() == hyg_words.DECISIONS_EMPTY and err == ""

    code, out, err = _run_decisions(empty_handler, "--json")
    assert code == 0 and err == ""
    assert json.loads(out) == {"count": 0, "estimated_seconds": 0, "items": []}

    waiting = {"count": 1, "estimated_seconds": 15, "items": [_safe_approval()]}
    code, out, err = _run_decisions(lambda req: httpx.Response(200, json=waiting), "--json")
    assert code == 1 and err == ""
    assert json.loads(out) == waiting


def test_non_tty_lists_without_mutating() -> None:
    calls: list[tuple[str, str]] = []
    items = [
        _safe_approval(),
        _safe_approval(
            sid="s-stake",
            aid="a-2",
            title="Checkout form",
            asks={"kind": "approval", "id": "a-2", "at_stake": True, "fits_banner": True},
            can_decide=False,
            must_read_reason=words.DECISION_MUST_READ_AT_STAKE,
            proof={"kind": "command", "text": "rm -rf dist", "note": words.DECISION_UNSANDBOXED_NOTE, "images": []},
            actions=[
                {"do": "review", "title": words.DECISION_REVIEW, "irreversible": True, "quiet": False},
                {"do": "refuse", "title": words.REFUSE, "irreversible": False, "quiet": True},
            ],
        ),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        return httpx.Response(200, json={"count": 2, "estimated_seconds": 40, "items": items})

    code, out, err = _run_decisions(handler, keyboard=None)
    assert code == 1
    assert calls == [("GET", "/api/decisions")]
    assert "2 decisions, under a minute" in out
    assert "1 of 2" in out and "2 of 2" in out
    assert "pytest -q" in out
    assert words.DECISION_MUST_READ_AT_STAKE in out
    assert hyg_words.DECISION_OPEN_IN_APP in out
    assert hyg_words.DECISIONS_NEEDS_TERMINAL in err


def test_safe_approval_allow_deny_later_aside_and_guard() -> None:
    sent: list[tuple[str, str, Any]] = []
    items = [
        _safe_approval(sid="s-1", aid="a-1", title="First"),
        _safe_approval(sid="s-2", aid="a-2", title="Second"),
        _safe_approval(sid="s-3", aid="a-3", title="Third"),
        _safe_approval(sid="s-4", aid="a-4", title="Fourth"),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        sent.append((request.method, request.url.raw_path.decode("ascii").split("?", 1)[0], body))
        if request.url.path == "/api/decisions":
            return httpx.Response(200, json={"count": 4, "estimated_seconds": 60, "items": items})
        return httpx.Response(200, json={"ok": True})

    kb = _FakeKeyboard(keys=["y", "n", "l", "s"])
    code, out, _ = _run_decisions(handler, keyboard=kb)
    assert code == 1
    assert "4 decisions, about a minute" in out
    assert kb.allowed_history == ["ynlsq", "ynlsq", "ynlsq", "ynlsq"]
    assert kb.wait_history == [None, None, None, None]

    assert sent[1] == ("POST", "/api/sessions/s-1/do", {"do": "allow", "why": "approval", "asks": "a-1"})
    assert sent[2] == ("POST", "/api/sessions/s-2/do", {"do": "refuse", "why": "approval", "asks": "a-2"})
    assert sent[3][0] == "PATCH" and sent[3][1] == "/api/sessions/s-3"
    later_value = sent[3][2]["later"]
    assert later_value != "needs_you" and later_value.endswith("Z")
    parsed = datetime.fromisoformat(later_value.replace("Z", "+00:00"))
    delta = (parsed - datetime.now(UTC)).total_seconds()
    assert 3500 <= delta <= 3700
    assert len(sent) == 4
    assert "1 decision still waiting" in out

    # All handled cleanly returns exit 0 and hides `1 of 1` for a single item.
    sent.clear()
    kb_one = _FakeKeyboard(keys=["y"])
    code, out, _ = _run_decisions(
        lambda req: httpx.Response(200, json={"count": 1, "estimated_seconds": 15, "items": [items[0]]}),
        keyboard=kb_one,
    )
    assert code == 0
    assert "1 decision, under a minute" in out
    assert "1 of 1" not in out


def test_defers_at_stake_diff_secret_lost_and_irreversible_items() -> None:
    sent: list[tuple[str, str, Any]] = []
    items = [
        _safe_approval(
            sid="s-stake",
            aid="a-stake",
            title="Delete dist",
            asks={"kind": "approval", "id": "a-stake", "at_stake": True, "fits_banner": True},
            can_decide=True,  # Client guard still refuses approval.
            proof={"kind": "command", "text": "rm -rf dist", "note": words.DECISION_UNSANDBOXED_NOTE, "images": []},
        ),
        _safe_approval(
            sid="s-nofit",
            aid="a-nofit",
            title="Long command",
            asks={"kind": "approval", "id": "a-nofit", "at_stake": False, "fits_banner": False},
            can_decide=False,
            must_read_reason=words.DECISION_MUST_READ_AT_STAKE,
        ),
        _safe_approval(
            sid="s-diff",
            aid="a-diff",
            title="Edit app",
            can_decide=True,  # Diff proof always defers.
            must_read_reason=words.DECISION_MUST_READ_DIFF,
            proof={"kind": "diff", "text": "@@ -1 +1 @@\n-a\n+b\n", "note": None, "images": []},
            actions=[
                {"do": "review", "title": words.DECISION_REVIEW, "irreversible": True, "quiet": False},
                {"do": "refuse", "title": words.REFUSE, "irreversible": False, "quiet": True},
            ],
        ),
        _safe_approval(
            sid="s-blank",
            aid="a-blank",
            title="Blank command",
            proof={"kind": "command", "text": "   ", "note": None, "images": []},
        ),
        {
            "session_id": "s-secret",
            "title": "Needs API key",
            "project": "harbor-api",
            "why": "secret",
            "line": "Waiting for STRIPE_KEY",
            "can_decide": False,
            "must_read_reason": words.DECISION_MUST_READ_SECRET,
            "proof": {"kind": "secret", "text": "Waiting for STRIPE_KEY", "note": None, "images": []},
            "actions": [{"do": "review", "title": words.DECISION_REVIEW, "irreversible": False, "quiet": False}],
        },
        {
            "session_id": "s-lost",
            "title": "Lost lines",
            "project": "harbor-api",
            "why": "lost",
            "line": "2 lines missing from main",
            "can_decide": False,
            "must_read_reason": words.DECISION_MUST_READ_LOST,
            "proof": {"kind": "lost", "text": "2 lines missing from main", "note": None, "images": []},
            "actions": [{"do": "review", "title": words.DECISION_REVIEW, "irreversible": False, "quiet": False}],
        },
        {
            "session_id": "s-land",
            "title": "Merge ready",
            "project": "harbor-api",
            "why": "checked",
            "line": "34 checks passed",
            "can_decide": True,
            "must_read_reason": None,
            "proof": {"kind": "checked", "text": "34 checks passed", "note": None, "images": []},
            "actions": [{"do": "land", "title": "Merge into main", "irreversible": True, "quiet": False}],
        },
        {
            "session_id": "s-sneak",
            "title": "Sneaky allow",
            "project": "harbor-api",
            "why": "other",
            "line": "Waiting",
            "can_decide": True,
            "must_read_reason": None,
            "proof": {"kind": "command", "text": "pytest -q", "note": None, "images": []},
            "actions": [{"do": "allow", "title": words.ALLOW, "irreversible": False, "quiet": False}],
        },
        {
            "session_id": "s-pr-open",
            "title": "Open PR checks",
            "project": "harbor-api",
            "why": "checks_failed",
            "line": "1 check failed on pull request 12",
            "can_decide": True,
            "must_read_reason": None,
            "proof": {"kind": "checks_failed", "text": "1 check failed on pull request 12", "note": None, "images": []},
            "actions": [{"do": "open_request", "title": words.OPEN_REQUEST, "irreversible": False, "quiet": False}],
        },
        {
            "session_id": "s-pr-clash",
            "title": "Open PR clash",
            "project": "harbor-api",
            "why": "request_open",
            "line": "Pull request 12 clashes with main on GitHub",
            "can_decide": True,
            "must_read_reason": None,
            "proof": {"kind": "request_open", "text": "Pull request 12 clashes with main on GitHub", "note": None, "images": []},
            "actions": [{"do": "open_request", "title": words.OPEN_REQUEST, "irreversible": False, "quiet": False}],
        },
        {
            "session_id": "s-deny-first",
            "title": "Deny only",
            "project": "harbor-api",
            "why": "other",
            "line": "Waiting",
            "can_decide": True,
            "must_read_reason": None,
            "proof": {"kind": "other", "text": "Waiting", "note": None, "images": []},
            "actions": [{"do": "deny", "title": words.REFUSE, "irreversible": False, "quiet": True}],
        },
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        sent.append((request.method, request.url.raw_path.decode("ascii").split("?", 1)[0], body))
        if request.url.path == "/api/decisions":
            return httpx.Response(200, json={"count": len(items), "estimated_seconds": 180, "items": items})
        return httpx.Response(200, json={"ok": True})

    kb = _FakeKeyboard(keys=["n", "s", "n", "s", "s", "s", "s", "s", "s", "s", "n"])
    code, out, _ = _run_decisions(handler, keyboard=kb)
    assert code == 1
    assert "11 decisions, about 3 minutes" in out
    assert out.count(hyg_words.DECISION_OPEN_IN_APP) == len(items)
    for allowed in kb.allowed_history:
        assert "y" not in allowed
    assert kb.allowed_history[0] == "nlsq"
    assert kb.allowed_history[4] == "lsq"
    assert kb.allowed_history[5] == "lsq"
    assert kb.allowed_history[6] == "lsq"
    assert kb.allowed_history[7] == "lsq"
    assert kb.allowed_history[8] == "lsq"
    assert kb.allowed_history[9] == "lsq"
    assert kb.allowed_history[10] == "nlsq"
    assert sent[1] == ("POST", "/api/sessions/s-stake/do", {"do": "refuse", "why": "approval", "asks": "a-stake"})
    assert sent[2] == ("POST", "/api/sessions/s-diff/do", {"do": "refuse", "why": "approval", "asks": "a-diff"})
    assert sent[3] == ("POST", "/api/sessions/s-deny-first/do", {"do": "deny", "why": "other"})
    assert len(sent) == 4


def test_safe_non_approval_action() -> None:
    sent: list[tuple[str, str, Any]] = []
    item = {
        "session_id": "s-clash",
        "title": "Router fix",
        "project": "harbor-api",
        "why": "clash",
        "line": "Main changed the same lines in router.ts",
        "can_decide": True,
        "must_read_reason": None,
        "proof": {"kind": "clash", "text": "router.ts\nold\n---\nnew", "note": None, "images": []},
        "actions": [{"do": "fix_clash", "title": words.FIX_CLASH, "irreversible": False, "quiet": False}],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        sent.append((request.method, request.url.raw_path.decode("ascii").split("?", 1)[0], body))
        if request.url.path == "/api/decisions":
            return httpx.Response(200, json={"count": 1, "estimated_seconds": 15, "items": [item]})
        return httpx.Response(200, json={"ok": True})

    kb = _FakeKeyboard(keys=["y"])
    code, out, _ = _run_decisions(handler, keyboard=kb)
    assert code == 0
    assert sent[1] == ("POST", "/api/sessions/s-clash/do", {"do": "fix_clash", "why": "clash"})
    assert "Resolve clash sent for “Router fix”." in out


def test_questions_use_question_endpoint_and_enforce_allow_custom() -> None:
    sent: list[tuple[str, str, Any]] = []
    items = [
        {
            "session_id": "s-q1",
            "title": "Date format",
            "project": "harbor-api",
            "why": "question",
            "line": "Which date format should it use?",
            "question_id": "q-1",
            "options": ["ISO 8601", "Day first"],
            "allow_custom": True,
            "can_decide": True,
            "must_read_reason": None,
            "proof": {"kind": "question", "text": "Which date format should it use?", "note": None, "images": []},
            "actions": [],
        },
        {
            "session_id": "s-q2",
            "title": "Output path",
            "project": "harbor-api",
            "why": "question",
            "line": "Where should it write?",
            "question_id": "q-2",
            "options": ["dist/", "build/"],
            "allow_custom": True,
            "can_decide": True,
            "must_read_reason": None,
            "proof": {"kind": "question", "text": "Where should it write?", "note": None, "images": []},
            "actions": [],
        },
        {
            "session_id": "s-q3",
            "title": "Strict choice",
            "project": "harbor-api",
            "why": "question",
            "line": "Pick one.",
            "question_id": "q-3",
            "options": ["Yes", "No"],
            "allow_custom": False,
            "can_decide": True,
            "must_read_reason": None,
            "proof": {"kind": "question", "text": "Pick one.", "note": None, "images": []},
            "actions": [],
        },
        {
            "session_id": "s-q4",
            "title": "Missing allow_custom",
            "project": "harbor-api",
            "why": "question",
            "line": "Pick one.",
            "question_id": "q-4",
            "options": ["A", "B"],
            "can_decide": True,
            "proof": {"kind": "question", "text": "Pick one.", "note": None, "images": []},
            "actions": [],
        },
        {
            "session_id": "s-q5",
            "title": "Stale question",
            "project": "harbor-api",
            "why": "question",
            "line": "Missing?",
            "question_id": "q-5",
            "options": ["A", "B"],
            "allow_custom": True,
            "can_decide": False,
            "must_read_reason": words.DECISION_MUST_READ_QUESTION_MISSING,
            "proof": {"kind": "question", "text": "Missing?", "note": None, "images": []},
            "actions": [],
        },
        {
            "session_id": "s-q6",
            "title": "Empty question",
            "project": "harbor-api",
            "why": "question",
            "line": "No choices.",
            "question_id": "q-6",
            "options": [],
            "allow_custom": False,
            "can_decide": True,
            "proof": {"kind": "question", "text": "No choices.", "note": None, "images": []},
            "actions": [],
        },
        {
            "session_id": "s-qdiff",
            "title": "Diff question",
            "project": "harbor-api",
            "why": "question",
            "line": "Apply this change?",
            "question_id": "q-diff",
            "options": ["Yes", "No"],
            "allow_custom": False,
            "can_decide": True,
            "proof": {"kind": "diff", "text": "@@ -1 +1 @@\n-a\n+b\n", "note": None, "images": []},
            "actions": [],
        },
        {
            "session_id": "s-qstake",
            "title": "At stake question",
            "project": "harbor-api",
            "why": "question",
            "line": "Delete everything?",
            "question_id": "q-stake",
            "asks": {"kind": "question", "id": "q-stake", "at_stake": True, "fits_banner": False},
            "options": ["Yes", "No"],
            "allow_custom": False,
            "can_decide": True,
            "proof": {"kind": "question", "text": "Delete everything?", "note": None, "images": []},
            "actions": [],
        },
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        sent.append((request.method, request.url.raw_path.decode("ascii").split("?", 1)[0], body))
        if request.url.path == "/api/decisions":
            return httpx.Response(200, json={"count": len(items), "estimated_seconds": 90, "items": items})
        return httpx.Response(200, json={"ok": True})

    kb = _FakeKeyboard(lines=["", "1", "out/custom"], keys=["2", "1", "s", "s", "s", "s"])
    code, out, _ = _run_decisions(handler, keyboard=kb)
    assert code == 1
    assert sent[1] == ("POST", "/api/questions/q-1", {"answer": "ISO 8601"})
    assert sent[2] == ("POST", "/api/questions/q-2", {"answer": "out/custom"})
    assert sent[3] == ("POST", "/api/questions/q-3", {"answer": "No"})
    assert sent[4] == ("POST", "/api/questions/q-4", {"answer": "A"})
    assert all("/do" not in path for _, path, _ in sent)
    assert kb.allowed_history[0] == "12lsq"
    assert kb.allowed_history[1] == "12lsq"
    assert kb.allowed_history[4] == "lsq"
    assert kb.allowed_history[5] == "lsq"
    assert out.count(hyg_words.DECISION_OPEN_IN_APP) == 4

    # Custom text is rejected locally when allow_custom is False and options exceed 9.
    sent.clear()
    many_opts = [f"Option {i}" for i in range(1, 12)]
    big_q = {
        "session_id": "s-qbig",
        "title": "Many options",
        "project": "harbor-api",
        "why": "question",
        "line": "Pick one.",
        "question_id": "q-big",
        "options": many_opts,
        "allow_custom": False,
        "can_decide": True,
        "proof": {"kind": "question", "text": "Pick one.", "note": None, "images": []},
        "actions": [],
    }
    kb_big = _FakeKeyboard(lines=["custom", "11"])
    code, _, err = _run_decisions(
        lambda req: httpx.Response(
            200,
            json={"count": 1, "estimated_seconds": 15, "items": [big_q]} if req.url.path == "/api/decisions" else {"ok": True},
        ),
        keyboard=kb_big,
    )
    assert code == 0
    assert hyg_words.DECISION_QUESTION_INVALID in err

    # Later works inside custom-answer question prompt.
    sent.clear()
    kb_later = _FakeKeyboard(lines=["l"])
    code, _, _ = _run_decisions(
        lambda req: (
            sent.append((req.method, req.url.path, json.loads(req.content) if req.content else None))
            or httpx.Response(
                200,
                json={"count": 1, "estimated_seconds": 15, "items": [items[0]]} if req.url.path == "/api/decisions" else {"ok": True},
            )
        ),
        keyboard=kb_later,
    )
    assert code == 0
    assert sent[1][0] == "PATCH" and sent[1][1] == "/api/sessions/s-q1"
    assert sent[1][2]["later"].endswith("Z")


def test_rule_steps_payload_sha256_deferrals_and_missing_r7_5_guards() -> None:
    sent: list[tuple[str, str, Any]] = []
    items = [
        _rule_step(rule_id="r/safe", step_run_id="sr 1", payload_sha256="sha-safe", session_id="s-linked"),
        _rule_step(rule_id="r-safe-no", step_run_id="sr-2", payload_sha256="sha-deny"),
        _rule_step(
            rule_id="r-ext",
            step_run_id="sr-3",
            payload_sha256="sha-ext",
            effect="external_once",
            can_decide=True,  # Client guard still blocks direct approval.
            must_read_reason=words.DECISION_MUST_READ_AT_STAKE,
        ),
        _rule_step(
            rule_id="r-chg",
            step_run_id="sr-4",
            payload_sha256="sha-chg",
            effect="change_rule",
            actions=[{"do": "review", "title": words.DECISION_REVIEW, "irreversible": True, "quiet": False}],
        ),
        _rule_step(
            rule_id="r-unc",
            step_run_id="sr-5",
            payload_sha256="sha-unc",
            is_uncertain=True,
            why="uncertain",
            actions=[
                {"do": "review", "title": words.DECISION_REVIEW, "irreversible": True, "quiet": False},
                {"do": "cancel", "title": "Cancel run", "irreversible": False, "quiet": True},
            ],
        ),
        _rule_step(rule_id="r-nohash", step_run_id="sr-6", payload_sha256=None, session_id="s-never-do"),
        _rule_step(rule_id="r-nostep", step_run_id=None, payload_sha256="sha-x", session_id="s-never-do"),
        {
            "title": "Partial rule flag",
            "project": "harbor-api",
            "why": "rule_step",
            "line": "Waiting",
            "can_decide": True,
            "proof": {"kind": "rule_step", "text": "check", "note": None, "images": []},
            "actions": [{"do": "allow", "title": words.ALLOW, "irreversible": False, "quiet": False}],
        },
        _rule_step(rule_id="r-diff", step_run_id="sr-9", payload_sha256="sha-diff", proof={"kind": "diff", "text": "@@ -1 +1 @@\n+x"}),
        _rule_step(rule_id="r-none-eff", step_run_id="sr-10", payload_sha256="sha-none", effect=None),
        _rule_step(rule_id="r-pub-eff", step_run_id="sr-11", payload_sha256="sha-pub", effect="publish"),
        _rule_step(
            rule_id="r-q-none-eff",
            step_run_id="sr-12",
            payload_sha256="sha-qn",
            why="question",
            effect=None,
            question_id="rq-none",
            options=["Yes", "No"],
            allow_custom=False,
        ),
        _rule_step(
            rule_id="r-q-send-eff",
            step_run_id="sr-13",
            payload_sha256="sha-qs",
            why="question",
            effect="send",
            question_id="rq-send",
            options=["Yes", "No"],
            allow_custom=False,
        ),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        sent.append((request.method, request.url.raw_path.decode("ascii").split("?", 1)[0], body))
        if request.url.path == "/api/decisions":
            return httpx.Response(200, json={"count": len(items), "estimated_seconds": 180, "items": items})
        return httpx.Response(200, json={"ok": True})

    kb = _FakeKeyboard(keys=["y", "n", "n", "s", "n", "s", "s", "s", "s", "s", "s", "s", "s"])
    code, out, _ = _run_decisions(handler, keyboard=kb)
    assert code == 1
    assert sent[1] == (
        "POST",
        "/api/rules/r%2Fsafe/steps/sr%201/decide",
        {"decision": "allow", "payload_sha256": "sha-safe"},
    )
    assert sent[2] == (
        "POST",
        "/api/rules/r-safe-no/steps/sr-2/decide",
        {"decision": "deny", "payload_sha256": "sha-deny"},
    )
    assert sent[3] == (
        "POST",
        "/api/rules/r-ext/steps/sr-3/decide",
        {"decision": "deny", "payload_sha256": "sha-ext"},
    )
    assert sent[4] == (
        "POST",
        "/api/rules/r-unc/steps/sr-5/decide",
        {"decision": "cancel", "payload_sha256": "sha-unc"},
    )
    assert all("/api/sessions/" not in path for _, path, _ in sent)
    assert "l" not in kb.allowed_history[0]
    for idx in (2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12):
        assert "y" not in kb.allowed_history[idx]
    assert out.count(hyg_words.DECISION_OPEN_IN_APP) == 11

    # 404 before r7-5 lands is caught cleanly and never stops later decisions.
    def missing_rule_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/decisions":
            return httpx.Response(
                200,
                json={"count": 2, "estimated_seconds": 30, "items": [_rule_step(), _safe_approval()]},
            )
        if request.url.path.startswith("/api/rules/"):
            return httpx.Response(404, json={"detail": "Not Found"})
        return httpx.Response(200, json={"ok": True})

    kb_404 = _FakeKeyboard(keys=["y", "y"])
    code, out, err = _run_decisions(missing_rule_handler, keyboard=kb_404)
    assert code == 1
    assert hyg_words.DECISION_RULE_UPDATE_MAC in err
    assert "Allowed “Rate limits”." in out


def test_conflicts_invisible_chars_and_quit() -> None:
    items = [
        _safe_approval(
            sid="s-1",
            aid="a-1",
            title="Weird\x1b[31m\u202eTitle\nFake",
            project="proj\u200b\nLine2\tTab",
            line="Waiting\u202e\nSpoofed",
            proof={"kind": "command", "text": "pytest -q\u200b\u2028echo extra\rnext", "note": "Note\nSpoof", "images": []},
        ),
        _safe_approval(
            sid="s-2",
            aid="a-2",
            title="Hidden trailing sep",
            why="other",
            line="pytest -q",
            can_decide=False,
            must_read_reason="Reason\nMore",
            proof={"kind": "rule_step", "text": "pytest -q\u2028", "note": None, "images": []},
            actions=[{"do": "review", "title": words.DECISION_REVIEW, "irreversible": False, "quiet": False}],
        ),
        {
            "session_id": "s-3",
            "title": "Spoofed option",
            "project": "harbor-api",
            "why": "question",
            "line": "Pick one",
            "question_id": "q-spoof",
            "options": ["ISO 8601\n  2 Delete all", "Day first"],
            "allow_custom": False,
            "can_decide": True,
            "proof": {"kind": "question", "text": "Pick one", "note": None, "images": []},
            "actions": [],
        },
        {
            "session_id": "s-4",
            "title": "Newline action",
            "project": "harbor-api",
            "why": "checks_failed",
            "line": "1 check failed",
            "can_decide": True,
            "proof": {"kind": "check", "text": "1 check failed", "note": None, "images": []},
            "actions": [{"do": "fix_checks", "title": "Fix\nnow", "irreversible": False, "quiet": False}],
        },
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/decisions":
            return httpx.Response(200, json={"count": 4, "estimated_seconds": 60, "items": items})
        return httpx.Response(409, json={"detail": words.NOT_OFFERED})

    kb = _FakeKeyboard(keys=["y", "s", "s", "q"])
    code, out, err = _run_decisions(handler, keyboard=kb)
    assert code == 1
    assert "\x1b" not in out and "\u202e" not in out and "\u200b" not in out
    assert "\u2028" not in out and "\r" not in out and "\t" not in out
    assert "\\u202e" in out and "\\u200b" in out
    assert "pytest -q\\u200b\\u2028echo extra\\u000dnext" in out
    assert "  pytest -q\\u2028" in out
    assert "1 ISO 8601\\u000a  2 Delete all" in out
    assert "\n  2 Delete all" not in out
    assert "proj\\u200b\\u000aLine2\\u0009Tab" in out
    assert "Waiting\\u202e\\u000aSpoofed" in out
    assert "Note\\u000aSpoof" in out
    assert "Reason\\u000aMore" in out
    assert "fix\\u000anow" in err
    assert words.NOT_OFFERED in err
    assert "4 decisions still waiting" in out


def test_malformed_items_summary_matches_json_and_exit_code() -> None:
    payload = {"count": 3, "estimated_seconds": 45, "items": [_safe_approval(sid="s-1", aid="a-1"), "bad", _safe_approval(sid="s-2", aid="a-2")]}

    jcode, jout, _ = _run_decisions(lambda req: httpx.Response(200, json=payload), "--json")
    assert jcode == 1
    parsed = json.loads(jout)
    assert parsed["count"] == 2 and len(parsed["items"]) == 2

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/decisions":
            return httpx.Response(200, json=payload)
        return httpx.Response(200, json={"ok": True})

    code, out, _ = _run_decisions(handler, keyboard=_FakeKeyboard(keys=["y", "y"]))
    assert code == 0
    assert "2 decisions, about a minute" in out
    assert "1 of 2" in out and "2 of 2" in out
    assert "3 decisions" not in out


def test_real_fastapi_app(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "proj")
    app = create_app(
        config=ServerConfig(token=KEY, default_workspace=str(tmp_path)),
        db=Database(tmp_path / "home" / "test.db"),
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        enable_mdns=False,
        enable_wormhole=False,
    )

    async def run() -> None:
        futures: list[asyncio.Future[str]] = []
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
                base_url="http://mac",
                headers={"Authorization": f"Bearer {KEY}"},
            ) as http,
        ):
            s_cmd = (await http.post("/api/sessions", json={"title": "Safe cmd", "workspace_path": str(repo)})).json()["id"]
            s_q = (await http.post("/api/sessions", json={"title": "Format q", "workspace_path": str(repo)})).json()["id"]
            s_later = (await http.post("/api/sessions", json={"title": "Later cmd", "workspace_path": str(repo)})).json()["id"]

            a_cmd = ApprovalRequest(
                id="a-real",
                session_id=s_cmd,
                tool_call_id="tc-1",
                tool_name="run_command",
                summary="Run pytest",
                arguments_json=json.dumps({"command": "pytest -q"}),
                command="pytest -q",
                sandboxed=True,
                created_at=utc_now(),
            )
            await app.state.db.create_approval(a_cmd)
            futures.append(app.state.agent.approvals.register(a_cmd, run_id="run-1"))
            await app.state.work._note_approval(s_cmd, a_cmd)

            q = UserQuestion(
                id="q-real",
                session_id=s_q,
                tool_call_id="tc-2",
                question="Which format?",
                options=["ISO 8601", "Day first"],
                allow_custom=True,
                created_at=utc_now(),
            )
            await app.state.db.create_question(q)
            futures.append(app.state.agent.questions.register(q, run_id="run-2"))
            await app.state.work._note_question(s_q, q.model_dump())

            a_later = ApprovalRequest(
                id="a-later",
                session_id=s_later,
                tool_call_id="tc-3",
                tool_name="run_command",
                summary="Run pytest",
                arguments_json=json.dumps({"command": "pytest -q"}),
                command="pytest -q",
                sandboxed=True,
                created_at=utc_now(),
            )
            await app.state.db.create_approval(a_later)
            futures.append(app.state.agent.approvals.register(a_later, run_id="run-3"))
            await app.state.work._note_approval(s_later, a_later)

            async with Mac("http://mac", KEY, client=http) as mac:
                try:
                    _, args, _ = read(["decisions"])
                    out, err = io.StringIO(), io.StringIO()

                    class _PromptKeyboard:
                        def __init__(self) -> None:
                            self._cursor = 0

                        def _next_chunk(self) -> str:
                            text = out.getvalue()
                            chunk = text[self._cursor :]
                            self._cursor = len(text)
                            return chunk

                        async def key(self, allowed: str, *, wait: float | None = None) -> str:
                            chunk = self._next_chunk()
                            # The previous confirmation can also contain a command title.
                            headers = [line for line in chunk.splitlines() if line.startswith(("Safe cmd  ", "Later cmd  "))]
                            assert len(headers) == 1, chunk
                            if headers[0].startswith("Safe cmd  "):
                                assert "y" in allowed
                                return "y"
                            assert "l" in allowed
                            return "l"

                        async def line(self, *, or_empty: bool = False) -> str:
                            chunk = self._next_chunk()
                            assert "Format q" in chunk, chunk
                            return "1"

                    kb = _PromptKeyboard()
                    code = await decisions.decisions(Desk(mac, Screen(out=out, err=err), kb, args))  # type: ignore[arg-type]
                    assert code == 0, err.getvalue()
                    assert await asyncio.wait_for(futures[0], timeout=2.0) == "approve"
                    assert await asyncio.wait_for(futures[1], timeout=2.0) == "ISO 8601"
                    assert not futures[2].done()
                    snoozed = (await http.get(f"/api/sessions/{s_later}")).json()["session"]["later_until"]
                    assert isinstance(snoozed, str) and snoozed != "needs_you" and snoozed.endswith("Z")

                    _, json_args, _ = read(["decisions", "--json"])
                    jout, _ = io.StringIO(), io.StringIO()
                    empty_code = await decisions.decisions(Desk(mac, Screen(out=jout, err=io.StringIO()), None, json_args))
                    assert empty_code == 0
                    assert json.loads(jout.getvalue()) == {"count": 0, "estimated_seconds": 0, "items": []}
                finally:
                    for fut in futures:
                        if not fut.done():
                            fut.cancel()
                    await asyncio.sleep(0)

    asyncio.run(run())


def test_cli_entrypoint_json_and_help(tmp_path: Path) -> None:
    reply_state: dict[str, Any] = {"body": {"count": 0, "estimated_seconds": 0, "items": []}}

    class FakeHelper(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/health":
                body = {"server_id": "srv-1"}
            elif self.path == "/api/decisions":
                body = reply_state["body"]
            else:
                self.send_response(404)
                self.end_headers()
                return
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_: Any) -> None: ...

    server = HTTPServer(("127.0.0.1", 0), FakeHelper)
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        cfg = tmp_path / "config.json"
        cfg.write_text(json.dumps({"token": "t" * 32, "server_id": "srv-1", "port": server.server_port}))
        server_dir = Path(__file__).resolve().parents[1]
        env = {
            **needed(tmp_path),
            "PATH": "/usr/bin:/bin",
            "HOME": str(tmp_path),
            "PYTHONPATH": str(server_dir),
            "HYPERGRAVITY_CONFIG": str(cfg),
            "HYPERGRAVITY_DB": str(tmp_path / "fake.db"),
        }

        empty = subprocess.run(
            [sys.executable, "-m", "hypergravity_server.hyg", "decisions", "--json"],
            env=env, cwd=tmp_path, text=True, capture_output=True, timeout=20,
        )
        assert empty.returncode == 0, empty.stderr
        assert json.loads(empty.stdout) == {"count": 0, "estimated_seconds": 0, "items": []}

        reply_state["body"] = {"count": 1, "estimated_seconds": 15, "items": [_safe_approval()]}
        waiting = subprocess.run(
            [sys.executable, "-m", "hypergravity_server.hyg", "decisions", "--json"],
            env=env, cwd=tmp_path, text=True, capture_output=True, timeout=20,
        )
        assert waiting.returncode == 1, waiting.stderr
        assert json.loads(waiting.stdout)["count"] == 1

        helped = subprocess.run(
            [sys.executable, "-m", "hypergravity_server.hyg", "help", "all"],
            env=env, cwd=tmp_path, text=True, capture_output=True, timeout=20,
        )
        assert helped.returncode == 0
        assert hyg_words.HELP_DECISIONS in helped.stdout
    finally:
        server.shutdown()
        server.server_close()


async def test_held_rule_question_reaches_the_waiting_step(tmp_path: Path) -> None:
    from hypergravity_server.rules_runner import canonical_payload_sha256
    from tests.test_rules_api import _schedule_spec

    repo = make_repo(tmp_path / "rule")
    app = create_app(
        config=ServerConfig(token=KEY, default_workspace=str(tmp_path)),
        db=Database(tmp_path / "home" / "test.db"),
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        enable_mdns=False, enable_wormhole=False,
    )
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
        base_url="http://mac", headers={"Authorization": f"Bearer {KEY}"},
    ) as http:
        store = app.state.rules_store
        payload = {"question": "Which format?", "options": ["CSV", "JSON"]}
        spec = _schedule_spec("format", steps=[
            {"id": "format", "kind": "ask", "effect": "read_only", **payload}
        ])
        created = await http.post("/api/rules", json={
            "project_path": str(repo), "spec": spec, "confirm": True,
        })
        assert created.status_code == 200, created.text
        run = await store.create_run(
            owner_kind="rule", owner_id="format", rule_id="format",
            trigger_kind="manual", state="waiting_approval", has_result=True,
        )
        _, sha = canonical_payload_sha256(payload)
        step = await store.begin_step(
            run_id=run["run_id"], owner_kind="rule", owner_id="format", step_id="format",
            attempt=1, kind="ask", effect="read_only", state="waiting_approval", payload_sha256=sha,
        )
        sid = step["step_run_id"]
        await store.update_step(sid, result_json={"payload": payload})
        out, err = io.StringIO(), io.StringIO()
        _, args, action = read(["decisions"])
        async with Mac("http://mac", KEY, client=http) as mac:
            result = await action(Desk(mac, Screen(out=out, err=err), _FakeKeyboard(lines=["CSV"]), args))
            assert result == 0, (out.getvalue(), err.getvalue())
        after = await store.get_step(sid)
        assert after["state"] == "succeeded", (out.getvalue(), err.getvalue())
        assert json.loads(after["result_json"])["answer"] == "CSV"


@pytest.mark.parametrize(("key", "step"), [("y", "allow"), ("n", "refuse")])
async def test_follow_answers_the_reviewed_git_hook(key: str, step: str) -> None:
    from unittest.mock import AsyncMock

    from hypergravity_server.hyg.follow import Follower
    from hypergravity_server.hyg.screen import Screen

    mac, keyboard = AsyncMock(), AsyncMock()
    keyboard.key.return_value = key
    stream = io.StringIO()
    follower = Follower(mac, Screen(stream, stream), keyboard, "s1")
    hook = {
        "id": "a1", "tool_name": "git_hook", "hook_name": "pre-commit",
        "hook_summary": "run checks", "hook_sha256": "a" * 64,
    }
    await follower._approve(hook)
    assert "pre-commit" in stream.getvalue() and "run checks" in stream.getvalue()
    mac.post.assert_awaited_once_with("/api/sessions/s1/do", {
        "do": step, "why": "approval", "asks": "a1", "hook_sha256": "a" * 64,
    })
