"""Tests for `hyg rules` subcommands, confirm gates, `--json` output, and exit codes."""

from __future__ import annotations

import asyncio
import io
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from hyg_review import run_review, with_preview

from hypergravity_server.hyg.confirm import NotConfirmed
from hypergravity_server import words
from hypergravity_server.hyg import rules
from hypergravity_server.hyg import words as hyg_words
from hypergravity_server.hyg.__main__ import HELP, main, read
from hypergravity_server.hyg.commands import Desk
from hypergravity_server.hyg.mac import HygProblem, Mac
from hypergravity_server.hyg.screen import Screen
from hypergravity_server.rules_file import rule_from_dict
from hypergravity_server.rules_schedule import parse_sentence


class _FakeKeyboard:
    def __init__(self, *, keys: list[str] | None = None, lines: list[str] | None = None) -> None:
        self._keys = list(keys or ())
        self._lines = list(lines or ())
        self.allowed_history: list[str] = []

    async def key(self, allowed: str, *, wait: float | None = None) -> str:
        self.allowed_history.append(allowed)
        if not self._keys:
            raise EOFError
        pressed = self._keys.pop(0)
        assert pressed in allowed, f"{pressed!r} not in allowed {allowed!r}"
        return pressed

    async def line(self, *, or_empty: bool = False) -> str:
        if not self._lines:
            raise EOFError
        return self._lines.pop(0)


def _run_rules(
    handler: Any,
    *argv: str,
    keyboard: _FakeKeyboard | None = None,
) -> tuple[int, str, str]:
    _, args, action = read(["rules", *argv])
    out, err = io.StringIO(), io.StringIO()
    screen = Screen(out=out, err=err)

    async def go() -> int:
        client = httpx.AsyncClient(base_url="http://127.0.0.1", transport=httpx.MockTransport(with_preview(handler)))
        async with Mac("http://127.0.0.1", "tok", client=client) as mac:
            desk = Desk(mac, screen, keyboard, args)  # type: ignore[arg-type]
            return await run_review(action(desk), err)  # type: ignore[arg-type]

    code = asyncio.run(go())
    return code, out.getvalue(), err.getvalue()


def _sample_spec(rule_id: str = "triage-issues", **overrides: Any) -> dict[str, Any]:
    spec: dict[str, Any] = {
        "schema": 1,
        "id": rule_id,
        "name": "Triage new issues",
        "sentence": "Every weekday at 8, look at new issues.",
        "when": {
            "kind": "schedule",
            "days": ["mon", "tue", "wed", "thu", "fri"],
            "time": "08:00",
            "zone": "America/Denver",
            "missed_policy": "once",
        },
        "where": {"project_rel": ".", "session": "new", "copy": True},
        "who": {"agent": "codex", "model": "default", "effort": "medium"},
        "may_do": {"mode": "agent", "commands": ["pytest"], "paths": ["src/"]},
        "stop": {
            "max_minutes": 15,
            "max_tokens": 100000,
            "max_runs_per_day": 6,
            "max_consecutive_failures": 3,
        },
        "steps": [
            {"id": "read_issues", "kind": "agent", "effect": "read_only", "prompt": "List new issues."},
        ],
    }
    spec.update(overrides)
    return spec


def _sample_rule(rule_id: str = "triage-issues", **overrides: Any) -> dict[str, Any]:
    rule: dict[str, Any] = {
        "id": rule_id,
        "name": "Triage new issues",
        "project_path": "/work/harbor-api",
        "file_path": f".hypergravity/rules/{rule_id}.toml",
        "enabled": True,
        "enabled_hash": "hash-1",
        "current_hash": "hash-1",
        "file_changed": False,
        "paused_reason": None,
        "hook_id": None,
        "hook_url": None,
        "has_webhook_secret": False,
        "next_due_at": "2026-12-28T15:00:00Z",
        "consecutive_failures": 0,
        "alerted_stop": False,
        "summary": "Weekdays 08:00, harbor-api, codex, own copy",
        "last_run": {
            "run_id": "run-1",
            "state": "succeeded",
            "has_result": False,
            "summary": None,
            "trigger_kind": "schedule",
            "started_at": "2026-12-26T15:00:00Z",
        },
        "relay_note": None,
        "spec": _sample_spec(rule_id),
        "held_steps": [],
    }
    rule.update(overrides)
    return rule


def _held_step(
    rule_id: str = "triage-issues",
    step_run_id: str = "sr-1",
    sha: str = "sha-abc",
    **overrides: Any,
) -> dict[str, Any]:
    step: dict[str, Any] = {
        "rule_id": rule_id,
        "step_run_id": step_run_id,
        "run_id": "run-held",
        "payload_sha256": sha,
        "effect": "external_once",
        "is_uncertain": False,
        "title": "Triage new issues",
        "why": "rule_step",
        "line": "Waiting to send",
        "proof": {"kind": "rule_step", "text": '{\n  "action": "send"\n}', "note": None, "images": []},
    }
    step.update(overrides)
    return step


def test_help_and_argument_validation() -> None:
    assert hyg_words.HELP_WITH_RULES in HELP
    for line in HELP.splitlines():
        assert len(line) <= 80, line

    name, args, action = read(["rules"])
    assert name == "rules" and action is rules.rules and args.what == []

    for sub in ("list", "pause", "resume"):
        parsed_name, _, parsed_action = read(["rules", sub, "--json"])
        assert parsed_name == "rules" and parsed_action is rules.rules

    read(["rules", "new", "Every", "weekday", "at", "8,", "run", "pytest"])
    read(["rules", "show", "my-rule"])
    read(["rules", "on", "my-rule"])
    read(["rules", "off", "my-rule"])
    read(["rules", "run", "my-rule"])
    read(["rules", "approve", "my-rule"])
    read(["rules", "approve", "my-rule", "sr-1"])
    read(["rules", "history", "my-rule", "--limit", "25", "--offset", "50", "--json"])

    for bad in (
        ["rules", "unknown"],
        ["rules", "list", "extra"],
        ["rules", "pause", "extra"],
        ["rules", "resume", "extra"],
        ["rules", "show"],
        ["rules", "show", "a", "b"],
        ["rules", "show", "../escape"],
        ["rules", "on", "a/b"],
        ["rules", "off"],
        ["rules", "run"],
        ["rules", "approve"],
        ["rules", "approve", "r1", "s1", "extra"],
        ["rules", "approve", "r1", ".."],
        ["rules", "history", "r1", "--limit", "0"],
        ["rules", "history", "r1", "--limit", "201"],
        ["rules", "history", "r1", "--offset", "-1"],
        ["rules", "list", "--limit", "10"],
        ["rules", "new", "--json"],
    ):
        with pytest.raises(HygProblem, match="."):
            read(bad)

    assert main(["rules", "unknown"]) == 2


def test_list_empty_and_populated_with_sanitizing() -> None:
    empty = {
        "paused_all": False,
        "disk_paused": False,
        "counts": {"on": 0, "paused": 0, "waiting": 0, "suggestions": 0, "total": 0, "summary": "None on"},
        "waiting": [],
        "suggestions": [],
        "rules": [],
    }
    code, out, err = _run_rules(lambda req: httpx.Response(200, json=empty))
    assert code == 0 and err == ""
    assert hyg_words.RULES_EMPTY in out

    code, out, err = _run_rules(lambda req: httpx.Response(200, json=empty), "list", "--json")
    assert code == 0 and err == ""
    assert json.loads(out) == empty

    populated = {
        "paused_all": True,
        "disk_paused": True,
        "counts": {"on": 1, "paused": 1, "waiting": 2, "suggestions": 1, "total": 2, "summary": "All stopped"},
        "waiting": [
            {"kind": "rule_paused", "rule_id": "docs-audit", "title": "Docs audit", "reason": "failed_three_times"},
            {
                "kind": "step_hold",
                "rule_id": "triage-issues",
                "step_run_id": "sr-9",
                "title": "Triage\x1b[31m\u202e\nSpoof",
                "line": "Waiting to send",
            },
        ],
        "suggestions": [
            {
                "id": "sg-1",
                "project_path": "/work/harbor-api",
                "target": "agents_md",
                "target_file": "AGENTS.md",
                "sentence": "Use single quotes.",
            }
        ],
        "rules": [
            _sample_rule("triage-issues"),
            _sample_rule("docs-audit", name="Docs audit", enabled=False, paused_reason="failed_three_times", consecutive_failures=3),
            _sample_rule("drift-rule", name="Drift rule", enabled=True, paused_reason=None, file_changed=True),
        ],
    }
    code, out, err = _run_rules(lambda req: httpx.Response(200, json=populated), "list")
    assert code == 0 and err == ""
    assert words.RULE_PAUSED_ALL in out
    assert words.RULE_DISK_LOW in out
    assert words.RULE_FAILED_THREE in out
    assert words.RULE_QUIET_NONE in out
    assert "hyg rules approve triage-issues sr-9" in out
    assert "Use single quotes." in out
    assert "\x1b" not in out and "\u202e" not in out and "\\u202e" in out and "\\u000aSpoof" in out
    active_section, paused_section = out.split(hyg_words.RULES_PAUSED, 1)
    assert "drift-rule" not in active_section
    assert "× drift-rule" in paused_section

    # Waiting rule_paused uses consecutive_failures from matching rule when waiting omits it.
    two_fail = {
        "paused_all": False,
        "disk_paused": False,
        "counts": {"on": 0, "paused": 1, "waiting": 1, "suggestions": 0, "total": 1, "summary": "0 on, 1 waiting"},
        "waiting": [{"kind": "rule_paused", "rule_id": "docs-audit", "title": "Docs audit", "reason": "failed_three_times"}],
        "suggestions": [],
        "rules": [
            _sample_rule("docs-audit", name="Docs audit", enabled=False, paused_reason="failed_three_times", consecutive_failures=2),
        ],
    }
    code, out, _ = _run_rules(lambda req: httpx.Response(200, json=two_fail), "list")
    assert code == 0
    assert out.count("Failed 2 times, stopped.") == 2
    assert words.RULE_FAILED_THREE not in out


def test_new_rule_strips_project_path_and_gates_on_tty(tmp_path: Path) -> None:
    preview = parse_sentence(
        "Every weekday at 8, look at new issues",
        zone="America/Denver",
        project_path=str(tmp_path),
    ).to_dict()
    assert "project_path" in preview["parts"]["where"]
    cleaned = rules._spec_from_parts(preview["parts"])
    assert "project_path" not in cleaned["where"]
    rule_from_dict(cleaned)

    sent: list[tuple[str, str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        sent.append((request.method, request.url.path, body))
        if request.url.path == "/api/rules/preview":
            return httpx.Response(200, json=preview)
        return httpx.Response(
            200,
            json=_sample_rule(
                "look-at-new-issues",
                hook_url="https://relay.example/v1/hooks/r/h",
                has_webhook_secret=True,
                webhook_secret="sec_once_123",
                relay_note=words.RULE_RELAY_MISSING,
            ),
        )

    # Non-TTY refuses before POST /api/rules (including with --json).
    with pytest.raises(NotConfirmed, match="terminal"):
        _run_rules(handler, "new", "-C", str(tmp_path), "Every weekday at 8, look at new issues", keyboard=None)
    assert [path for _, path, _ in sent] == ["/api/rules/preview"]

    sent.clear()
    with pytest.raises(NotConfirmed, match="terminal"):
        _run_rules(handler, "new", "-C", str(tmp_path), "--json", "Every weekday at 8, look at new issues", keyboard=None)
    assert [path for _, path, _ in sent] == ["/api/rules/preview"]

    # Pressing n cancels without creating.
    sent.clear()
    code, out, err = _run_rules(
        handler,
        "new",
        "-C",
        str(tmp_path),
        "Every weekday at 8, look at new issues",
        keyboard=_FakeKeyboard(keys=["n"]),
    )
    assert code == 1 and out == "" and hyg_words.RULES_NOTHING_CHANGED in err
    assert hyg_words.RULES_LIMITS_NOTE in err
    assert [path for _, path, _ in sent] == ["/api/rules/preview"]

    # Pressing y creates and enables the rule, strips where.project_path, and prints one-time secret.
    sent.clear()
    kb = _FakeKeyboard(keys=["y"])
    code, out, err = _run_rules(handler, "new", "-C", str(tmp_path), "Every weekday at 8, look at new issues", keyboard=kb)
    assert code == 0
    assert sent[1][0] == "POST" and sent[1][1] == "/api/rules"
    assert sent[1][2]["confirm"] is True and sent[1][2]["enabled"] is True
    assert sent[1][2]["project_path"] == str(tmp_path.resolve())
    assert "project_path" not in sent[1][2]["spec"]["where"]
    assert "sec_once_123" not in out
    assert f"{hyg_words.RULES_WEBHOOK_SECRET_ONCE}\nsec_once_123" in err
    assert words.RULE_RELAY_MISSING in out

    # --json keeps stdout clean JSON only.
    sent.clear()
    code, out, err = _run_rules(
        handler,
        "new",
        "-C",
        str(tmp_path),
        "--json",
        "Every weekday at 8, look at new issues",
        keyboard=_FakeKeyboard(keys=["y"]),
    )
    assert code == 0
    assert hyg_words.RULES_LIMITS_NOTE in err
    assert hyg_words.RULES_WEBHOOK_SECRET_ONCE not in err
    assert json.loads(out)["webhook_secret"] == "sec_once_123"

    # Unrecognized sentence stops cleanly without prompting or creating.
    sent.clear()
    unrecognized = parse_sentence("sometime later check things", zone="UTC", project_path=str(tmp_path)).to_dict()
    code, out, err = _run_rules(
        lambda req: (
            sent.append((req.method, req.url.path, None))
            or httpx.Response(200, json=unrecognized)
        ),
        "new",
        "-C",
        str(tmp_path),
        "sometime later check things",
        keyboard=_FakeKeyboard(keys=["y"]),
    )
    assert code == 1 and err == ""
    assert "Couldn’t recognize" in out
    assert [path for _, path, _ in sent] == ["/api/rules/preview"]


def test_show_on_off_and_run_flows() -> None:
    rule = _sample_rule(
        file_changed=True,
        paused_reason="file_changed",
        enabled=False,
        diff="@@ -1 +1 @@\n-old\n+new\n",
        hook_url="https://relay.example/v1/hooks/r/h",
        has_webhook_secret=True,
        held_steps=[_held_step()],
    )
    sent: list[tuple[str, str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        sent.append((request.method, request.url.path, body))
        if request.method == "GET" and request.url.path == "/api/rules/triage-issues":
            return httpx.Response(200, json=rule)
        if request.url.path == "/api/rules/triage-issues/enable":
            return httpx.Response(200, json=_sample_rule(enabled=body["enabled"]))
        return httpx.Response(200, json={"run": {"run_id": "run-9", "state": "succeeded", "has_result": True, "summary": "Drafted fix", "trigger_kind": "manual", "steps": []}})

    code, out, _ = _run_rules(handler, "show", "triage-issues")
    assert code == 0
    assert words.RULE_FILE_CHANGED in out
    assert "+new" in out
    assert "https://relay.example/v1/hooks/r/h" in out
    assert "hyg rules approve triage-issues sr-1" in out

    # Turning on requires TTY confirm and sends expected_hash.
    sent.clear()
    with pytest.raises(NotConfirmed, match="terminal"):
        _run_rules(handler, "on", "triage-issues", keyboard=None)
    assert [method for method, _, _ in sent] == ["GET"]

    sent.clear()
    code, _, err = _run_rules(handler, "on", "triage-issues", keyboard=_FakeKeyboard(keys=["n"]))
    assert code == 1 and hyg_words.RULES_NOTHING_CHANGED in err
    assert "+new" in err
    assert [method for method, _, _ in sent] == ["GET"]

    sent.clear()
    code, out, _ = _run_rules(handler, "on", "triage-issues", keyboard=_FakeKeyboard(keys=["y"]))
    assert code == 0
    assert sent[1] == ("POST", "/api/rules/triage-issues/enable", {"enabled": True, "expected_hash": "hash-1"})
    assert hyg_words.rule_turned_on("Triage new issues") in out

    # Missing current_hash fails closed before prompting.
    no_hash = _sample_rule(current_hash=None)
    with pytest.raises(HygProblem, match=words.RULE_FILE_CHANGED):
        _run_rules(lambda req: httpx.Response(200, json=no_hash), "on", "triage-issues", keyboard=_FakeKeyboard(keys=["y"]))

    # Turning off works without a TTY.
    sent.clear()
    code, out, _ = _run_rules(handler, "off", "triage-issues", keyboard=None)
    assert code == 0
    assert sent[0] == ("POST", "/api/rules/triage-issues/enable", {"enabled": False, "expected_hash": None})
    assert hyg_words.rule_turned_off("Triage new issues") in out

    # Run refuses file_changed, paused, and disabled rules before prompting.
    with pytest.raises(HygProblem, match=words.RULE_FILE_CHANGED):
        _run_rules(handler, "run", "triage-issues", keyboard=_FakeKeyboard(keys=["y"]))
    disabled = _sample_rule(enabled=False)
    with pytest.raises(HygProblem, match=words.RULE_TURN_ON_FIRST):
        _run_rules(lambda req: httpx.Response(200, json=disabled), "run", "triage-issues", keyboard=_FakeKeyboard(keys=["y"]))

    # Enabled rule run gates on TTY confirm, derives timeout from max_minutes, and handles states.
    enabled_rule = _sample_rule(enabled=True)
    long_rule = _sample_rule(
        enabled=True,
        spec=_sample_spec(
            stop={
                "max_minutes": 120,
                "max_tokens": 100000,
                "max_runs_per_day": 6,
                "max_consecutive_failures": 3,
            }
        ),
    )
    sent.clear()
    seen_timeouts: list[Any] = []

    def run_handler(state: str, *, rule_obj: dict[str, Any] = enabled_rule, steps: list[dict[str, Any]] | None = None) -> Any:
        def _inner(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content) if request.content else None
            sent.append((request.method, request.url.path, body))
            seen_timeouts.append(request.extensions.get("timeout"))
            if request.method == "GET":
                return httpx.Response(200, json=rule_obj)
            return httpx.Response(
                200,
                json={"run": {"run_id": "run-9", "state": state, "has_result": True, "summary": "Result", "trigger_kind": "manual", "steps": steps or []}},
            )

        return _inner

    with pytest.raises(NotConfirmed, match="terminal"):
        _run_rules(run_handler("succeeded"), "run", "triage-issues", keyboard=None)
    assert [method for method, _, _ in sent] == ["GET"]

    sent.clear()
    seen_timeouts.clear()
    code, out, _ = _run_rules(run_handler("succeeded"), "run", "triage-issues", keyboard=_FakeKeyboard(keys=["y"]))
    assert code == 0 and sent[1] == ("POST", "/api/rules/triage-issues/run", {"confirm": True})
    assert seen_timeouts[1]["read"] >= 960
    assert "Result" in out

    seen_timeouts.clear()
    code, _, _ = _run_rules(run_handler("succeeded", rule_obj=long_rule), "run", "triage-issues", keyboard=_FakeKeyboard(keys=["y"]))
    assert code == 0 and seen_timeouts[1]["read"] >= 7260

    code, out, _ = _run_rules(
        run_handler(
            "waiting_approval",
            steps=[{"step_run_id": "sr-next", "step_id": "approve_send", "kind": "gate", "effect": "external_once", "state": "waiting_approval"}],
        ),
        "run",
        "triage-issues",
        keyboard=_FakeKeyboard(keys=["y"]),
    )
    assert code == 0 and "hyg rules approve triage-issues sr-next" in out

    code, out, err = _run_rules(run_handler("failed"), "run", "triage-issues", "--json", keyboard=_FakeKeyboard(keys=["y"]))
    assert code == 1 and hyg_words.rule_run_confirm("Triage new issues") in err
    assert json.loads(out)["run"]["state"] == "failed"

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json=enabled_rule)
        raise httpx.ReadTimeout("timed out")

    with pytest.raises(HygProblem, match="hyg rules show triage-issues"):
        _run_rules(timeout_handler, "run", "triage-issues", keyboard=_FakeKeyboard(keys=["y"]))

    # enabled=True with file_changed=True shows paused/× and displays full prompt, question, and file_content.
    long_prompt = "Check every issue carefully and summarize all failing tests " * 4 + "END_OF_PROMPT"
    long_question = "First line of question\nSecond line with details\nEND_OF_QUESTION"
    changed_enabled = _sample_rule(
        enabled=True,
        paused_reason=None,
        file_changed=True,
        diff=None,
        file_content='name = "Edited rule"\nnote = "bad\u202e"',
        spec=_sample_spec(
            steps=[
                {"id": "step_a", "kind": "agent", "effect": "read_only", "prompt": long_prompt},
                {"id": "step_b", "kind": "ask", "effect": "read_only", "question": long_question},
            ]
        ),
    )
    code, out, _ = _run_rules(lambda req: httpx.Response(200, json=changed_enabled), "show", "triage-issues")
    assert code == 0
    assert "× Triage new issues  triage-issues, paused" in out
    assert "● Triage new issues" not in out
    assert "END_OF_PROMPT" in out
    assert "END_OF_QUESTION" in out
    assert "File content" in out and 'name = "Edited rule"' in out and "bad\\u202e" in out and "\u202e" not in out

    code, _, err = _run_rules(lambda req: httpx.Response(200, json=changed_enabled), "on", "triage-issues", keyboard=_FakeKeyboard(keys=["n"]))
    assert code == 1
    assert "END_OF_PROMPT" in err and "END_OF_QUESTION" in err and "File content" in err


def test_approve_gate_uncertain_and_question() -> None:
    sent: list[tuple[str, str, Any]] = []

    def make_handler(steps: list[dict[str, Any]], result_state: str = "succeeded") -> Any:
        def _handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content) if request.content else None
            sent.append((request.method, request.url.path, body))
            if request.method == "GET":
                return httpx.Response(200, json=_sample_rule(held_steps=steps))
            return httpx.Response(
                200,
                json={"run": {"run_id": "run-held", "state": result_state, "has_result": True, "summary": "Done", "steps": []}},
            )

        return _handler

    # Non-TTY refuses before POST.
    with pytest.raises(HygProblem, match=hyg_words.RULES_NEEDS_TERMINAL):
        _run_rules(make_handler([_held_step()]), "approve", "triage-issues", "sr-1", keyboard=None)
    assert [method for method, _, _ in sent] == ["GET"]

    # Missing payload_sha256 fails closed.
    with pytest.raises(HygProblem, match=words.RULE_DECISION_CONFLICT):
        _run_rules(make_handler([_held_step(payload_sha256=None)]), "approve", "triage-issues", "sr-1", keyboard=_FakeKeyboard(keys=["y"]))

    # Multiple held steps require explicit step ID.
    with pytest.raises(HygProblem, match="sr-1, sr-2"):
        _run_rules(make_handler([_held_step(step_run_id="sr-1"), _held_step(step_run_id="sr-2")]), "approve", "triage-issues", keyboard=_FakeKeyboard(keys=["y"]))

    # Gate allow/deny/cancel/quit bound to payload_sha256.
    sent.clear()
    kb_allow = _FakeKeyboard(keys=["y"])
    code, out, err = _run_rules(make_handler([_held_step()]), "approve", "triage-issues", keyboard=kb_allow)
    assert code == 0 and kb_allow.allowed_history == ["yncq"]
    assert "sha-abc" in err and "action" in err
    assert sent[1] == (
        "POST",
        "/api/rules/triage-issues/steps/sr-1/decide",
        {"decision": "allow", "payload_sha256": "sha-abc"},
    )
    assert hyg_words.rule_decision_sent("allow", "triage-issues") in out

    sent.clear()
    code, _, _ = _run_rules(make_handler([_held_step()], result_state="cancelled"), "approve", "triage-issues", "sr-1", keyboard=_FakeKeyboard(keys=["n"]))
    assert code == 0 and sent[1][2] == {"decision": "deny", "payload_sha256": "sha-abc"}

    sent.clear()
    code, _, _ = _run_rules(make_handler([_held_step()], result_state="failed"), "approve", "triage-issues", "sr-1", keyboard=_FakeKeyboard(keys=["y"]))
    assert code == 1

    # Next hold (waiting_approval) after allowing step 1 exits 0 and prints the next approve hint.
    def next_hold_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            rule_obj = _sample_rule(
                held_steps=[
                    _held_step(
                        proof={
                            "kind": "rule_step",
                            "text": json.dumps({"step_id": "draft_fix", "action": "send"}),
                            "note": None,
                            "images": [],
                        }
                    )
                ],
                spec=_sample_spec(
                    steps=[
                        {"id": "draft_fix", "kind": "gate", "effect": "external_once", "action": "send", "timeout_seconds": 600},
                    ]
                ),
            )
            return httpx.Response(200, json=rule_obj)
        assert request.extensions["timeout"]["read"] >= 1560
        return httpx.Response(
            200,
            json={
                "run": {
                    "run_id": "run-held",
                    "state": "waiting_approval",
                    "has_result": True,
                    "summary": "Waiting to push",
                    "steps": [
                        {"step_run_id": "sr-2", "step_id": "approve_push", "kind": "gate", "effect": "external_once", "state": "waiting_approval"}
                    ],
                }
            },
        )

    code, out, _ = _run_rules(next_hold_handler, "approve", "triage-issues", "sr-1", keyboard=_FakeKeyboard(keys=["y"]))
    assert code == 0 and "hyg rules approve triage-issues sr-2" in out

    # Timeout during approve points to hyg rules show ID.
    def decide_timeout_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json=_sample_rule(held_steps=[_held_step()]))
        raise httpx.ReadTimeout("timed out")

    with pytest.raises(HygProblem, match="hyg rules show triage-issues"):
        _run_rules(decide_timeout_handler, "approve", "triage-issues", "sr-1", keyboard=_FakeKeyboard(keys=["y"]))

    # Blank or non-string entries in options do not shift displayed numbering vs selected answer.
    sent.clear()
    sparse_q = _held_step(
        step_run_id="sr-sparse",
        why="question",
        effect="read_only",
        options=["", "   ", 123, "Fix now", "Skip"],
        allow_custom=False,
    )
    kb_sparse = _FakeKeyboard(keys=["1"])
    code, _, err = _run_rules(make_handler([sparse_q]), "approve", "triage-issues", "sr-sparse", keyboard=kb_sparse)
    assert code == 0 and kb_sparse.allowed_history == ["12ncq"]
    assert "1 Fix now" in err and "2 Skip" in err and "3 Skip" not in err
    assert sent[1][2] == {"decision": "allow", "payload_sha256": "sha-abc", "answer": "Fix now"}

    sent.clear()
    sparse_q_custom = dict(sparse_q, allow_custom=True)
    code, _, err = _run_rules(make_handler([sparse_q_custom]), "approve", "triage-issues", "sr-sparse", keyboard=_FakeKeyboard(lines=["2"]))
    assert code == 0
    assert "1 Fix now" in err and "2 Skip" in err
    assert sent[1][2] == {"decision": "allow", "payload_sha256": "sha-abc", "answer": "Skip"}

    # Uncertain step never exposes allow (`y`), only mark_done / cancel / quit.
    sent.clear()
    uncertain = _held_step(step_run_id="sr-unc", why="uncertain", is_uncertain=True)
    kb_unc = _FakeKeyboard(keys=["m"])
    code, _, err = _run_rules(make_handler([uncertain]), "approve", "triage-issues", "sr-unc", keyboard=kb_unc)
    assert code == 0 and kb_unc.allowed_history == ["mcq"]
    assert words.RULE_UNCERTAIN in err
    assert sent[1][2] == {"decision": "mark_done", "payload_sha256": "sha-abc"}

    # Question step sends selected option or custom answer.
    sent.clear()
    question = _held_step(
        step_run_id="sr-q",
        why="question",
        effect="read_only",
        options=["Fix now", "Skip"],
        allow_custom=True,
    )
    code, _, _ = _run_rules(make_handler([question]), "approve", "triage-issues", "sr-q", keyboard=_FakeKeyboard(lines=["2"]))
    assert code == 0
    assert sent[1][2] == {"decision": "allow", "payload_sha256": "sha-abc", "answer": "Skip"}

    sent.clear()
    code, _, _ = _run_rules(make_handler([question]), "approve", "triage-issues", "sr-q", keyboard=_FakeKeyboard(lines=["Leave comment"]))
    assert code == 0
    assert sent[1][2] == {"decision": "allow", "payload_sha256": "sha-abc", "answer": "Leave comment"}

    sent.clear()
    strict_q = _held_step(
        step_run_id="sr-sq",
        why="question",
        effect="read_only",
        options=["Yes", "No"],
        allow_custom=False,
    )
    kb_sq = _FakeKeyboard(keys=["1"])
    code, _, _ = _run_rules(make_handler([strict_q]), "approve", "triage-issues", "sr-sq", keyboard=kb_sq)
    assert code == 0 and kb_sq.allowed_history == ["12ncq"]
    assert sent[1][2] == {"decision": "allow", "payload_sha256": "sha-abc", "answer": "Yes"}


def test_pause_resume_history_and_old_helper() -> None:
    sent: list[tuple[str, str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        sent.append((request.method, str(request.url), body))
        if request.url.path == "/api/rules/pause-all":
            return httpx.Response(200, json={"paused_all": body["paused"], "disk_paused": not body["paused"]})
        if request.url.path == "/api/rules/triage-issues/runs":
            return httpx.Response(
                200,
                json={
                    "limit": 10,
                    "offset": 5,
                    "runs": [
                        {
                            "run_id": "run-q",
                            "state": "succeeded",
                            "has_result": 0,
                            "summary": words.RULE_QUIET_NONE,
                            "trigger_kind": "schedule",
                            "started_at": "2026-12-26T15:00:00Z",
                            "steps": [
                                {
                                    "step_run_id": "sr-q",
                                    "step_id": "check_issues",
                                    "kind": "agent",
                                    "effect": "read_only",
                                    "state": "succeeded",
                                }
                            ],
                        },
                        {
                            "run_id": "run-2",
                            "state": "failed",
                            "has_result": True,
                            "summary": "Timed out",
                            "trigger_kind": "manual",
                            "tokens_used": 1200,
                            "started_at": "2026-12-26T16:00:00Z",
                            "steps": [
                                {
                                    "step_run_id": "sr-2",
                                    "step_id": "draft_fix",
                                    "kind": "agent",
                                    "effect": "local_copy",
                                    "state": "failed",
                                    "error": "timed out\u202e",
                                }
                            ],
                        },
                    ],
                },
            )
        return httpx.Response(404, json={"detail": "Not Found"})

    # Pause runs without TTY confirm.
    code, out, _ = _run_rules(handler, "pause", keyboard=None)
    assert code == 0 and words.RULE_PAUSED_ALL in out
    assert sent[0][2] == {"paused": True}

    # Resume requires TTY confirm and surfaces disk_paused.
    sent.clear()
    with pytest.raises(NotConfirmed, match="terminal"):
        _run_rules(handler, "resume", keyboard=None)
    assert sent == []

    code, out, err = _run_rules(handler, "resume", keyboard=_FakeKeyboard(keys=["n"]))
    assert code == 1 and hyg_words.RULES_NOTHING_CHANGED in err and sent == []

    code, out, _ = _run_rules(handler, "resume", keyboard=_FakeKeyboard(keys=["y"]))
    assert code == 0 and sent[0][2] == {"paused": False}
    assert hyg_words.RULES_RESUMED_ALL in out and words.RULE_DISK_LOW in out

    # History forwards pagination flags, prints quiet runs concisely, and escapes errors.
    sent.clear()
    code, out, _ = _run_rules(handler, "history", "triage-issues", "--limit", "10", "--offset", "5")
    assert code == 0
    assert "limit=10" in sent[0][1] and "offset=5" in sent[0][1]
    assert words.RULE_QUIET_NONE in out
    assert "run-q" not in out and "check_issues" not in out and "succeeded" not in out
    assert "Timed out" in out and "1,200 tokens" in out
    assert "timed out\\u202e" in out and "\u202e" not in out

    code, out, err = _run_rules(handler, "history", "triage-issues", "--limit", "10", "--offset", "5", "--json")
    assert code == 0 and err == ""
    assert len(json.loads(out)["runs"]) == 2

    # Older helper 404 maps to the Rules update message.
    with pytest.raises(HygProblem, match=hyg_words.RULES_UPDATE_MAC):
        _run_rules(handler, "list")
