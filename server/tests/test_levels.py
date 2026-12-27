"""True models and thinking levels across Claude Code, Codex, Antigravity and hyg."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import Any

import aiosqlite
import pytest
from fastapi.testclient import TestClient
from test_agent_setup import Mac, mac, running  # noqa: F401
from test_agents import Desk, desk, put_stand_in  # noqa: F401

from hypergravity_server import words
from hypergravity_server.agent import build_system_prompt
from hypergravity_server.agents import checks
from hypergravity_server.agents.checks import AgentInfo, AgentModel
from hypergravity_server.agents.turn import AgentTurn
from hypergravity_server.config import ServerConfig
from hypergravity_server.db import Database
from hypergravity_server.efforts import ORDER, is_effort, nearest, ordered
from hypergravity_server.hyg import __main__ as hyg_main
from hypergravity_server.hyg import commands as hyg_commands
from hypergravity_server.hyg.mac import HygProblem
from hypergravity_server.lifecycle import CommandRegistry
from hypergravity_server.main import create_app
from hypergravity_server.models import ModelInfo, SessionSummary
from hypergravity_server.work_texts import _pick_agent

# All models from the contract table and their real levels.
TABLE_MODELS: dict[str, list[str]] = {
    "Opus 5.5": ["low", "medium", "high", "xhigh", "max"],
    "Opus 4.6": ["low", "medium", "high", "max"],
    "Haiku 4.5": [],
    "Codex GPT-6.3-Astra": ["low", "medium", "high", "xhigh", "max", "ultra", "persistent"],
    "Codex GPT-6-Sol": ["low", "medium", "high", "xhigh", "max", "ultra"],
    "Codex GPT-6-Luna": ["low", "medium", "high", "xhigh", "max"],
    "Antigravity Neon": ["low", "medium", "high", "xhigh"],
    "Antigravity Brisk": ["low", "medium", "high"],
    "Antigravity Orchestrator": [],
    "Local Muse Glimmer": ["low", "medium", "high", "xhigh"],
    "Local Qwen 3.5": ["none", "low", "medium", "xhigh"],
    "Local Gemma 4": ["none", "on"],
    "Local Inkling 2": ["none", "minimal", "low", "medium", "high", "xhigh", "max"],
    "Local Flint": [],
}

# Expected `nearest(wished, known)` for every distinct level set in the table.
EXPECTED_NEAREST: dict[tuple[str, ...], dict[str, str | None]] = {
    ("low", "medium", "high", "xhigh", "max"): {
        "none": "low", "on": "low", "minimal": "low", "low": "low", "medium": "medium",
        "high": "high", "xhigh": "xhigh", "max": "max", "ultra": "max", "persistent": "max",
        "future": "max",
    },
    ("low", "medium", "high", "max"): {
        "none": "low", "on": "low", "minimal": "low", "low": "low", "medium": "medium",
        "high": "high", "xhigh": "max", "max": "max", "ultra": "max", "persistent": "max",
        "future": "max",
    },
    (): {level: None for level in (*ORDER, "future")},
    ("low", "medium", "high", "xhigh", "max", "ultra", "persistent"): {
        "none": "low", "on": "low", "minimal": "low", "low": "low", "medium": "medium",
        "high": "high", "xhigh": "xhigh", "max": "max", "ultra": "ultra",
        "persistent": "persistent", "future": "persistent",
    },
    ("low", "medium", "high", "xhigh", "max", "ultra"): {
        "none": "low", "on": "low", "minimal": "low", "low": "low", "medium": "medium",
        "high": "high", "xhigh": "xhigh", "max": "max", "ultra": "ultra", "persistent": "ultra",
        "future": "ultra",
    },
    ("low", "medium", "high", "xhigh"): {
        "none": "low", "on": "low", "minimal": "low", "low": "low", "medium": "medium",
        "high": "high", "xhigh": "xhigh", "max": "xhigh", "ultra": "xhigh",
        "persistent": "xhigh", "future": "xhigh",
    },
    ("low", "medium", "high"): {
        "none": "low", "on": "low", "minimal": "low", "low": "low", "medium": "medium",
        "high": "high", "xhigh": "high", "max": "high", "ultra": "high", "persistent": "high",
        "future": "high",
    },
    ("none", "low", "medium", "xhigh"): {
        "none": "none", "on": "low", "minimal": "low", "low": "low", "medium": "medium",
        "high": "xhigh", "xhigh": "xhigh", "max": "xhigh", "ultra": "xhigh",
        "persistent": "xhigh", "future": "xhigh",
    },
    ("none", "on"): {
        "none": "none", "on": "on", "minimal": "on", "low": "on", "medium": "on",
        "high": "on", "xhigh": "on", "max": "on", "ultra": "on", "persistent": "on",
        "future": "on",
    },
    ("none", "minimal", "low", "medium", "high", "xhigh", "max"): {
        "none": "none", "on": "minimal", "minimal": "minimal", "low": "low", "medium": "medium",
        "high": "high", "xhigh": "xhigh", "max": "max", "ultra": "max", "persistent": "max",
        "future": "max",
    },
}


# ------------------------------------------------------------------ efforts.py


def test_nearest_for_every_pair_in_the_table() -> None:
    assert ORDER == (
        "none", "on", "minimal", "low", "medium", "high", "xhigh", "max", "ultra", "persistent"
    )
    # Every wished level against every model in the table, in normal and reversed input order.
    for model_name, known in TABLE_MODELS.items():
        table = EXPECTED_NEAREST[tuple(known)]
        for wished, expected in table.items():
            assert nearest(wished, known) == expected, f"{wished} -> {model_name}"
            assert nearest(wished, list(reversed(known))) == expected

    # Every (source model, target model) pair in the table.
    for src_name, src_levels in TABLE_MODELS.items():
        for dst_name, dst_levels in TABLE_MODELS.items():
            table = EXPECTED_NEAREST[tuple(dst_levels)]
            for wished in src_levels:
                assert nearest(wished, dst_levels) == table[wished], f"{src_name}({wished}) -> {dst_name}"

    # An unknown future level is preserved when the model knows it and falls back to highest otherwise.
    assert ordered(["turbo", "high", "low", "high", "deep_think"]) == ["low", "high", "turbo", "deep_think"]
    assert nearest("turbo", ["low", "high", "turbo"]) == "turbo"
    assert nearest("turbo", ["low", "high"]) == "high"
    assert nearest("turbo", ["none", "on"]) == "on"


def test_effort_word_validation_and_system_prompt(tmp_path: Path) -> None:
    for good in (*ORDER, "a", "a" * 24, "deep_think", "level-2"):
        assert is_effort(good)
    for bad in ("", "HIGH", "1low", "-low", "_low", "low high", "low!", "low\n", "a" * 25, "café"):
        assert not is_effort(bad)

    for wished, strength in (
        ("none", "8"),
        ("on", "8"),
        ("minimal", "8"),
        ("low", "8"),
        ("medium", "32"),
        ("high", "256"),
        ("xhigh", "512"),
        ("max", "512"),
        ("ultra", "512"),
        ("persistent", "512"),
    ):
        session = SessionSummary(
            id="s1",
            title="Test",
            workspace_path=str(tmp_path),
            model_id="muse-glimmer-1.5-30b-mlx",
            reasoning_effort=wished,
            created_at="2026-12-25T00:00:00Z",
            updated_at="2026-12-25T00:00:00Z",
        )
        assert f"Reasoning strength: {strength}." in build_system_prompt(session)


# --------------------------------------------------------------- Claude checks


def test_claude_reports_versions_stands_for_and_order(
    mac: Mac, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scratch = tmp_path / "claude-scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))

    mac.install("claude")
    claude = mac.becomes("claude", "ready")
    models = claude["models"]
    assert [m["id"] for m in models] == [
        "default",
        "opus",
        "sonnet",
        "haiku",
        "fable",
        "claude-opus-4-6",
        "claude-haiku-4-5",
        "claude-opus-4-8",
    ]
    assert [m["name"] for m in models] == [
        "Its default",
        "Opus 5.5",
        "Sonnet 5.5",
        "Haiku 5.5",
        "Fable 5.2",
        "Opus 4.6",
        "Haiku 4.5",
        "Opus 4.8",
    ]
    assert models[0]["stands_for"] == "Opus 5.5"
    assert all(m["stands_for"] is None for m in models[1:])
    assert [m["is_older"] for m in models] == [False, False, False, False, False, True, True, True]
    assert models[0]["efforts"] == ["low", "medium", "high", "xhigh", "max"]
    assert models[5]["efforts"] == ["low", "medium", "high", "max"]
    assert models[6]["efforts"] == []
    assert all(m["default_effort"] is None for m in models)
    assert claude["default_model"] == "default"
    assert claude["notes"] == [words.EXTERNAL_TAINT_BOUNDARY]
    # The probe temp folder is removed.
    assert list(scratch.iterdir()) == []


def test_claude_other_short_names_come_before_older_versions(mac: Mac) -> None:
    mac.install("claude")
    custom = {
        "type": "control_response",
        "response": {
            "subtype": "success",
            "request_id": "models",
            "response": {
                "models": [
                    {"value": "claude-opus-4-7", "displayName": "Opus 4.7", "supportedEffortLevels": ["high", "low"]},
                    {"value": "spark", "displayName": "Spark 1.0", "supportedEffortLevels": ["low", "turbo"]},
                    {"value": "default", "displayName": "Default (recommended)", "resolvedModel": "claude-sonnet-5-5", "supportedEffortLevels": ["low", "high"]},
                    {"value": "claude-fable-5-1", "displayName": "Fable 5.1"},
                    {"value": "sonnet", "displayName": "Sonnet 5.5", "resolvedModel": "claude-sonnet-5-5", "supportedEffortLevels": ["low", "high"]},
                ],
                "account": {"email": "sam@example.com", "organizationName": "Sam"},
            },
        },
    }
    mac.put("claude", "claude-init", json.dumps(custom))
    claude = mac.becomes("claude", "ready")
    assert [m["id"] for m in claude["models"]] == [
        "default",
        "sonnet",
        "spark",
        "claude-opus-4-7",
        "claude-fable-5-1",
    ]
    assert claude["models"][0]["stands_for"] == "Sonnet 5.5"
    assert claude["models"][2]["efforts"] == ["low", "turbo"]
    assert claude["models"][3]["efforts"] == ["low", "high"]
    assert claude["models"][4]["efforts"] == []


@pytest.mark.parametrize("mode", ["rubbish", "error", "bad-shape"])
def test_claude_fallback_and_account_never_leaks(
    mac: Mac, caplog: pytest.LogCaptureFixture, mode: str
) -> None:
    caplog.set_level(logging.DEBUG)
    mac.install("claude")
    mac.put("claude", "claude-init", mode)
    mac.put("claude", "claude-help-efforts", "low, medium, high, max")
    claude = mac.becomes("claude", "ready")
    assert claude["notes"] == [words.EXTERNAL_TAINT_BOUNDARY]
    assert [(m["id"], m["name"], m["efforts"], m["is_older"], m["stands_for"]) for m in claude["models"]] == [
        ("default", "Its default", ["low", "medium", "high", "max"], False, None),
        ("opus", "Opus", ["low", "medium", "high", "max"], False, None),
        ("sonnet", "Sonnet", ["low", "medium", "high", "max"], False, None),
        ("haiku", "Haiku", ["low", "medium", "high", "max"], False, None),
        ("fable", "Fable", ["low", "medium", "high", "max"], False, None),
    ]
    dumped = json.dumps(claude)
    assert "sam@example.com" not in dumped + caplog.text
    assert "Sam" not in dumped + caplog.text


def test_claude_hang_times_out_kills_children_and_cleans_folder(
    mac: Mac, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(checks, "_CLAUDE_MODELS_TIMEOUT", 1.0)
    scratch = tmp_path / "hang-scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))

    mac.install("claude")
    mac.put("claude", "claude-init", "hang")
    claude = mac.becomes("claude", "ready")
    assert [m["id"] for m in claude["models"]] == ["default", "opus", "sonnet", "haiku", "fable"]
    assert claude["models"][0]["efforts"] == ["low", "medium", "high", "max"]
    assert claude["notes"] == [words.EXTERNAL_TAINT_BOUNDARY]
    assert list(scratch.iterdir()) == []
    assert not running(mac.folder)
    pid_file = mac.places["claude"] / "hang-child.pid"
    assert pid_file.exists()
    child_pid = int(pid_file.read_text().strip())
    for _ in range(50):
        try:
            os.kill(child_pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.02)
    else:
        raise AssertionError(f"Child process {child_pid} still running")


def test_claude_hang_after_reply_still_returns_models_and_stops(
    mac: Mac, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scratch = tmp_path / "after-scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))

    mac.install("claude")
    mac.put("claude", "claude-init", "hang-after")
    claude = mac.becomes("claude", "ready")
    assert claude["models"][0]["stands_for"] == "Opus 5.5"
    assert list(scratch.iterdir()) == []
    assert not running(mac.folder)


async def test_claude_probe_cancellation_kills_group_and_updates_registry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    programs = tmp_path / "programs"
    put_stand_in(programs / "claude")
    (programs / "claude-init").write_text("hang-after")
    scratch = tmp_path / "cancel-scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))

    registry_file = tmp_path / "test.commands"
    registry = CommandRegistry(registry_file)
    monkeypatch.setattr(CommandRegistry, "_shared", registry)

    in_shutdown = asyncio.Event()
    seen_pid: list[int] = []
    real_end = checks._end_claude_probe

    async def tracked_end(process: asyncio.subprocess.Process, *, gently: bool) -> None:
        seen_pid.append(process.pid)
        in_shutdown.set()
        await real_end(process, gently=gently)

    monkeypatch.setattr(checks, "_end_claude_probe", tracked_end)

    env = {"PATH": f"{programs}:/usr/bin:/bin", "HOME": str(tmp_path)}
    task = asyncio.create_task(checks._claude_models(str(programs / "claude"), env))
    await asyncio.wait_for(in_shutdown.wait(), 5.0)
    await asyncio.sleep(0.05)

    assert len(seen_pid) == 1
    pid = seen_pid[0]
    assert registry_file.exists()
    assert str(pid) in json.loads(registry_file.read_text())

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert not registry_file.exists()
    assert list(scratch.iterdir()) == []
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    child_pid = int((programs / "hang-after-child.pid").read_text().strip())
    for _ in range(50):
        try:
            os.kill(child_pid, 0)
        except ProcessLookupError:
            break
        await asyncio.sleep(0.02)
    else:
        raise AssertionError(f"Child process {child_pid} still running")
    assert not running(programs)


def test_claude_help_effort_parser_handles_bracket_styles() -> None:
    assert checks._claude_help_efforts("  --effort <level>  Effort (low, medium, high, max)\n") == [
        "low", "medium", "high", "max"
    ]
    assert checks._claude_help_efforts('  --effort <level>  Effort (choices: "high", "low", "max")\n') == [
        "low", "high", "max"
    ]
    assert checks._claude_help_efforts("  --effort <level>  Effort [low|medium|high|xhigh|max]\n") == [
        "low", "medium", "high", "xhigh", "max"
    ]
    assert checks._claude_help_efforts(
        "  --effort <level>  Effort level\n                    (low, medium, high)\n  --model <m>\n"
    ) == ["low", "medium", "high"]
    assert checks._claude_help_efforts("  --effort <level>  Effort level\n") == []
    assert (
        checks._claude_help_efforts(
            "  --effort <level>  Effort level for the current session\n"
            "  -f, --format <fmt>  Output format (text, json, stream-json)\n"
        )
        == []
    )
    assert (
        checks._claude_help_efforts(
            "  --effort <level>  Effort level for the current session\n"
            "\n"
            "Formats (text, json, stream-json)\n"
        )
        == []
    )
    assert (
        checks._claude_help_efforts(
            "  --effort <level>  Effort level\n"
            "                    (low, medium, high)\n"
            "  -f, --format <fmt>  Output format (text, json)\n"
        )
        == ["low", "medium", "high"]
    )


# ------------------------------------------------------ Codex and Antigravity


def test_codex_reports_default_effort_and_varied_level_counts(mac: Mac) -> None:
    mac.install("codex")
    codex = mac.becomes("codex", "ready")
    assert codex["default_model"] == "gpt-6.3-astra"
    by_id = {m["id"]: m for m in codex["models"]}
    assert list(by_id) == ["gpt-6.3-astra", "gpt-6-luna", "gpt-plain"]
    assert by_id["gpt-6.3-astra"]["efforts"] == [
        "low", "medium", "high", "xhigh", "max", "ultra", "persistent"
    ]
    assert by_id["gpt-6.3-astra"]["default_effort"] == "medium"
    assert by_id["gpt-6-luna"]["efforts"] == ["low", "medium", "high", "xhigh", "max"]
    assert by_id["gpt-6-luna"]["default_effort"] == "high"
    assert by_id["gpt-plain"]["efforts"] == []
    assert by_id["gpt-plain"]["default_effort"] is None


@pytest.mark.parametrize(
    ("agent", "said"),
    [
        ("claude", {"opus": "Most capable", "default": "Opus 5.5 for complex work", "claude-opus-4-8": "Earlier Opus"}),
        ("codex", {
            "gpt-6.3-astra": "Frontier model for complex coding, research, and real-world work.", "gpt-6-luna": None,
        }),
        ("antigravity", {"neon": None, "brisk": "Quick answers"}),
    ],
)
def test_what_a_maker_says_about_a_model_is_passed_on(mac: Mac, agent: str, said: dict[str, str | None]) -> None:
    mac.install(agent)
    models = {m["id"]: m["description"] for m in mac.becomes(agent, "ready")["models"]}
    assert {model: models[model] for model in said} == said


def test_a_codex_model_with_a_successor_in_the_list_is_an_older_one(mac: Mac) -> None:
    def listed(id: str, upgrade: Any = None, **more: Any) -> dict[str, Any]:
        return {"model": id, "displayName": id.upper(), "description": "", "upgrade": upgrade, **more}

    mac.install("codex")
    mac.put("codex", "models", json.dumps([
        listed("gpt-6.3-astra", isDefault=True),
        listed("gpt-6-luna", None),
        listed("gpt-5.5", "gpt-6.3-astra"),
        listed("gpt-5.4", "gpt-7-hidden"),
        listed("gpt-7-hidden", hidden=True),
        listed("gpt-odd", {"model": "gpt-6.3-astra"}),
        listed("gpt-self", "gpt-self"),
    ]))
    codex = mac.becomes("codex", "ready")
    assert {m["id"]: m["is_older"] for m in codex["models"]} == {
        "gpt-6.3-astra": False, "gpt-6-luna": False, "gpt-5.5": True, "gpt-5.4": False, "gpt-odd": False,
        "gpt-self": False,
    }


def test_a_small_model_drafts_texts_also_when_it_is_an_older_one() -> None:
    small = AgentModel(id="gpt-5.4-mini", name="GPT-5.4-Mini", is_older=True)
    newer = AgentModel(id="gpt-6-mini", name="GPT-6-Mini")
    codex = AgentInfo(id="codex", name="Codex", state="ready", default_model="gpt-6.3-astra")
    codex.models = [AgentModel(id="gpt-6.3-astra", name="GPT-6.3-Astra"), small]
    assert _pick_agent([codex], "codex") == (codex, "gpt-5.4-mini")
    codex.models.append(newer)
    assert _pick_agent([codex], "codex") == (codex, "gpt-6-mini")


def test_a_description_that_is_no_sentence_is_left_out_or_cut() -> None:
    raw = [
        {"value": "sonnet", "displayName": "Sonnet", "description": "  Best for\n everyday   tasks "},
        {"value": "opus", "displayName": "Opus", "description": {"text": "no"}},
        {"value": "haiku", "displayName": "Haiku", "description": " "},
        {"value": "fable", "displayName": "Fable", "description": "word " * 500},
    ]
    said = {m.id: m.description for m in checks._parse_claude_models(raw)}
    assert (said["sonnet"], said["opus"], said["haiku"]) == ("Best for everyday tasks", None, None)
    assert len(said["fable"] or "") == 300


def test_antigravity_reports_levels_for_each_model(mac: Mac) -> None:
    mac.install("antigravity")
    agy = mac.becomes("antigravity", "ready")
    assert agy["default_model"] == "neon"
    by_id = {m["id"]: m for m in agy["models"]}
    assert list(by_id) == ["neon", "brisk", "orchestrator"]
    assert by_id["neon"]["efforts"] == ["low", "medium", "high", "xhigh"]
    assert by_id["neon"]["default_effort"] == "high"
    assert by_id["brisk"]["efforts"] == ["low", "medium", "high"]
    assert by_id["brisk"]["default_effort"] == "medium"
    assert by_id["orchestrator"]["efforts"] == []
    assert by_id["orchestrator"]["default_effort"] is None


@pytest.mark.parametrize("fail_mode", ["error", "hang", "one", "stuck"])
def test_antigravity_failure_keeps_initial_model_and_gives_others_no_levels(
    mac: Mac, monkeypatch: pytest.MonkeyPatch, fail_mode: str
) -> None:
    monkeypatch.setattr(checks, "_ANTIGRAVITY_LEVELS_TIMEOUT", 0.5)
    mac.install("antigravity")
    mac.put("antigravity", "agy-config-fail", fail_mode)
    agy = mac.becomes("antigravity", "ready")
    by_id = {m["id"]: m for m in agy["models"]}
    assert by_id["neon"]["efforts"] == ["low", "medium", "high", "xhigh"]
    assert by_id["neon"]["default_effort"] == "high"
    assert by_id["brisk"]["efforts"] == []
    assert by_id["brisk"]["default_effort"] is None
    assert by_id["orchestrator"]["efforts"] == []
    assert by_id["orchestrator"]["default_effort"] is None
    assert "acp" not in running(mac.folder)


# ----------------------------------------------------------- Sessions at work


async def test_claude_at_work_uses_nearest_and_omits_effort_when_none(desk: Desk) -> None:
    await desk.runner.agents.settled()

    # Session with `max` on Opus 5.5 passes `--effort max`.
    session = await desk.session("claude", model_id="opus", reasoning_effort="max")
    assert await desk.says(session, "hello") == "completed"
    args = desk.notes("args")[-1]
    assert args[args.index("--effort") + 1] == "max"

    # Switching to Opus 4.6 with `xhigh` uses nearest (`max`), while DB keeps `xhigh`.
    await desk.runner.db.update_session(session.id, model_id="claude-opus-4-6", reasoning_effort="xhigh")
    assert await desk.says(session, "again") == "completed"
    args = desk.notes("args")[-1]
    assert args[args.index("--model") + 1] == "claude-opus-4-6"
    assert args[args.index("--effort") + 1] == "max"
    saved = await desk.runner.db.get_session(session.id)
    assert saved is not None and saved.reasoning_effort == "xhigh"

    # Switching to Haiku 4.5 (no levels) omits `--effort`, while DB keeps `xhigh`.
    await desk.runner.db.update_session(session.id, model_id="claude-haiku-4-5")
    assert await desk.says(session, "third") == "completed"
    args = desk.notes("args")[-1]
    assert args[args.index("--model") + 1] == "claude-haiku-4-5"
    assert "--effort" not in args
    saved = await desk.runner.db.get_session(session.id)
    assert saved is not None and saved.reasoning_effort == "xhigh"

    # Switching to default with `ultra` uses `max`.
    await desk.runner.db.update_session(session.id, model_id="default", reasoning_effort="ultra")
    assert await desk.says(session, "fourth") == "completed"
    args = desk.notes("args")[-1]
    assert "--model" not in args
    assert args[args.index("--effort") + 1] == "max"

    # Unlisted model (levels not known): the word goes on as it is.
    await desk.runner.db.update_session(session.id, model_id="claude-future-9", reasoning_effort="turbo")
    assert await desk.says(session, "fifth") == "completed"
    args = desk.notes("args")[-1]
    assert args[args.index("--effort") + 1] == "turbo"


async def test_codex_at_work_uses_nearest_and_omits_when_none(desk: Desk) -> None:
    await desk.runner.agents.settled()

    def last_turn_params() -> dict[str, Any]:
        lines = [json.loads(line) for line in desk.notes_file.read_text().splitlines()]
        return [line["params"] for line in lines if line.get("method") == "turn/start"][-1]

    # Astra supports `persistent`.
    session = await desk.session("codex", model_id="gpt-6.3-astra", reasoning_effort="persistent")
    assert await desk.says(session, "hello") == "completed"
    assert last_turn_params()["effort"] == "persistent"

    # Luna tops out at `max`; DB keeps `persistent`.
    await desk.runner.db.update_session(session.id, model_id="gpt-6-luna")
    assert await desk.says(session, "second") == "completed"
    assert last_turn_params()["effort"] == "max"
    saved = await desk.runner.db.get_session(session.id)
    assert saved is not None and saved.reasoning_effort == "persistent"

    # Model with no levels omits `effort`.
    await desk.runner.db.update_session(session.id, model_id="gpt-plain")
    assert await desk.says(session, "third") == "completed"
    assert "effort" not in last_turn_params()

    # When Codex tells no models at all, the level goes on as it is.
    (desk.notes_file.parent / "gone").write_text("model/list")
    desk.runner.agents.recheck("codex")
    await desk.runner.agents.settled()
    await desk.runner.db.update_session(session.id, model_id="default", reasoning_effort="max")
    assert await desk.says(session, "fourth") == "completed"
    assert last_turn_params()["effort"] == "max"


async def test_antigravity_at_work_reads_new_options_after_model_switch(desk: Desk) -> None:
    await desk.runner.agents.settled()

    def config_calls() -> list[tuple[str, str]]:
        lines = [json.loads(line) for line in desk.notes_file.read_text().splitlines()]
        return [
            (line["params"]["configId"], line["params"]["value"])
            for line in lines
            if line.get("method") == "session/set_config_option"
        ]

    # Direct start on Brisk with `max`: sets model first, sees Brisk's options, sends `high`.
    brisk = await desk.session("antigravity", model_id="brisk", reasoning_effort="max")
    assert await desk.says(brisk, "hello") == "completed"
    assert config_calls()[-2:] == [("model", "brisk"), ("thought_level", "high")]
    saved = await desk.runner.db.get_session(brisk.id)
    assert saved is not None and saved.reasoning_effort == "max"

    # Direct start on Orchestrator: sets model, sends no `thought_level`.
    desk.notes_file.unlink()
    orch = await desk.session("antigravity", model_id="orchestrator", reasoning_effort="high")
    assert await desk.says(orch, "hello") == "completed"
    assert config_calls() == [("model", "orchestrator")]

    # Inside one live ACP process: Neon -> Brisk -> Orchestrator -> Default (Neon).
    desk.notes_file.unlink()
    live_session = await desk.session("antigravity", model_id="default", reasoning_effort="max")
    turn = AgentTurn(desk.runner, live_session, "live-run")
    driver = await desk.runner.agents.driver("antigravity", turn, None)

    async def chosen(model: str) -> None:
        await desk.runner.db.update_session(live_session.id, model_id=model)
        turn.begins(live_session.model_copy(update={"model_id": model}))

    await driver.open()
    try:
        assert (await driver.prompt("first", [])).outcome == "completed"
        await chosen("brisk")
        assert (await driver.prompt("second", [])).outcome == "completed"
        await chosen("orchestrator")
        assert (await driver.prompt("third", [])).outcome == "completed"
        await chosen("default")
        assert (await driver.prompt("fourth", [])).outcome == "completed"
    finally:
        await driver.close()

    assert config_calls() == [
        ("thought_level", "xhigh"),
        ("model", "brisk"),
        ("thought_level", "high"),
        ("model", "orchestrator"),
        ("model", "neon"),
        ("thought_level", "xhigh"),
    ]


async def test_antigravity_uses_catalog_fallback_when_config_options_missing(desk: Desk) -> None:
    await desk.runner.agents.settled()
    (desk.notes_file.parent / "agy-config-fail").write_text("no-options")

    def config_calls() -> list[tuple[str, str]]:
        lines = [json.loads(line) for line in desk.notes_file.read_text().splitlines()]
        return [
            (line["params"]["configId"], line["params"]["value"])
            for line in lines
            if line.get("method") == "session/set_config_option"
        ]

    # Switching to Brisk returns `{}` without `configOptions`: catalog fallback sends `low`.
    desk.notes_file.unlink(missing_ok=True)
    brisk_low = await desk.session("antigravity", model_id="brisk", reasoning_effort="low")
    assert await desk.says(brisk_low, "hello") == "completed"
    assert config_calls() == [("model", "brisk"), ("thought_level", "low")]

    # Requesting `max` on Brisk maps via catalog fallback to `high`.
    desk.notes_file.unlink(missing_ok=True)
    brisk_max = await desk.session("antigravity", model_id="brisk", reasoning_effort="max")
    assert await desk.says(brisk_max, "hello") == "completed"
    assert config_calls() == [("model", "brisk"), ("thought_level", "high")]

    # Orchestrator has no levels in the catalog: no `thought_level` request is sent.
    desk.notes_file.unlink(missing_ok=True)
    orch = await desk.session("antigravity", model_id="orchestrator", reasoning_effort="high")
    assert await desk.says(orch, "hello") == "completed"
    assert config_calls() == [("model", "orchestrator")]

    # An ACP agent that omits `configOptions` and rejects `thought_level` still completes the turn.
    (desk.notes_file.parent / "agy-config-fail").unlink()
    (desk.notes_file.parent / "gone").write_text("models")
    desk.runner.agents.recheck("antigravity")
    await desk.runner.agents.settled()
    desk.notes_file.unlink(missing_ok=True)
    plain = await desk.session("antigravity", model_id="default", reasoning_effort="high")
    assert await desk.says(plain, "hello") == "completed"
    assert config_calls() == [("thought_level", "high")]


# -------------------------------------------- API validation & old DB sessions


def test_session_api_accepts_max_and_rejects_non_words_with_422(
    tmp_path: Path,
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    cfg = ServerConfig(token="key", default_workspace=str(ws))
    app = create_app(
        config=cfg, db=Database(tmp_path / "test.db"), enable_mdns=False, enable_wormhole=False
    )
    headers = {"Authorization": "Bearer key"}
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        # `max`, `persistent`, `none`, `on`, and future words are accepted.
        created = client.post(
            "/api/sessions",
            json={"workspace_path": str(ws), "agent_id": "claude", "reasoning_effort": "max"},
            headers=headers,
        )
        assert created.status_code == 200
        sid = created.json()["id"]
        assert created.json()["reasoning_effort"] == "max"

        for level in ("persistent", "none", "on", "minimal", "future_level-2"):
            patched = client.patch(
                f"/api/sessions/{sid}", json={"reasoning_effort": level}, headers=headers
            )
            assert patched.status_code == 200
            assert patched.json()["reasoning_effort"] == level

        # Invalid effort values are rejected with 422 on both POST and PATCH.
        for bad in ("", "HIGH", "1low", "-low", "two words", "bad!", "low\n", "a" * 25):
            r_post = client.post(
                "/api/sessions",
                json={"workspace_path": str(ws), "reasoning_effort": bad},
                headers=headers,
            )
            assert r_post.status_code == 422, bad
            r_patch = client.patch(
                f"/api/sessions/{sid}", json={"reasoning_effort": bad}, headers=headers
            )
            assert r_patch.status_code == 422, bad

        # ModelInfo exposes `efforts` in the contract shape.
        assert ModelInfo(id="m", display_name="M").efforts == []
        assert ModelInfo(id="m", display_name="M", efforts=["none", "on"]).efforts == ["none", "on"]


async def test_old_sessions_in_database_still_load_and_patch(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    db_path = tmp_path / "old.db"
    async with aiosqlite.connect(str(db_path)) as conn:
        await conn.execute(
            """
            CREATE TABLE sessions (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                workspace_path TEXT NOT NULL,
                model_id TEXT NOT NULL,
                reasoning_effort TEXT NOT NULL DEFAULT 'medium',
                auto_approve INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        for sid, effort in (("old-1", "low"), ("old-2", "medium"), ("old-3", "high"), ("old-4", "xhigh")):
            await conn.execute(
                """
                INSERT INTO sessions (id, title, workspace_path, model_id, reasoning_effort, auto_approve, created_at, updated_at)
                VALUES (?, 'Old', ?, 'default', ?, 0, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')
                """,
                (sid, str(ws), effort),
            )
        await conn.commit()

    db = Database(db_path)
    await db.init()
    loaded = {s.id: s.reasoning_effort for s in await db.list_sessions()}
    assert loaded == {"old-1": "low", "old-2": "medium", "old-3": "high", "old-4": "xhigh"}
    updated = await db.update_session("old-2", reasoning_effort="max")
    assert updated is not None and updated.reasoning_effort == "max"


# ------------------------------------------------------------------------ hyg


class _BridgeMac:
    """Connects hyg commands to a TestClient helper without launching a subprocess."""

    def __init__(
        self,
        client: TestClient,
        local_models: list[dict[str, Any]] | None = None,
        settings: dict[str, Any] | None = None,
    ) -> None:
        self._client = client
        self._headers = {"Authorization": "Bearer key"}
        self._local_models = local_models
        self._settings = settings

    async def get(self, path: str, **more: Any) -> Any:
        if path == "/api/models" and self._local_models is not None:
            return {"models": self._local_models}
        if path == "/api/settings" and self._settings is not None:
            return self._settings
        more.pop("limit", None)
        resp = self._client.get(path, headers=self._headers, **more)
        assert resp.is_success, resp.text
        return resp.json()

    async def post(self, path: str, body: dict[str, Any] | None = None, **more: Any) -> Any:
        more.pop("limit", None)
        resp = self._client.post(path, json=body or {}, headers=self._headers, **more)
        assert resp.is_success, resp.text
        return resp.json()

    async def patch(self, path: str, body: dict[str, Any]) -> Any:
        resp = self._client.patch(path, json=body, headers=self._headers)
        assert resp.is_success, resp.text
        return resp.json()


def test_hyg_help_and_effort_validation(mac: Mac, tmp_path: Path) -> None:
    assert "how long to think, such as low, medium, or high" in hyg_main.HELP

    # Parser accepts any level word (no fixed four-word choice list).
    for level in ("max", "ultra", "persistent", "none", "on", "future_word"):
        assert hyg_main.read(["--effort", level, "hello"])[1].effort == level
        assert hyg_main.read(["go", "--effort", level, "next"])[1].effort == level

    for agent in ("claude", "codex", "antigravity"):
        mac.install(agent)
        mac.becomes(agent, "ready")

    local_models = [
        {"id": "gemma-4", "display_name": "Gemma 4", "engine": "mlx", "loaded": True, "efforts": ["none", "on"]},
        {"id": "flint", "display_name": "Flint", "engine": "mlx", "loaded": False, "efforts": []},
    ]
    bridge = _BridgeMac(mac.helper, local_models=local_models)

    async def check(agent: str, model: str | None, effort: str) -> None:
        await hyg_commands.check_effort(bridge, agent, model, effort)  # type: ignore[arg-type]

    # Valid levels pass.
    asyncio.run(check("claude", "opus", "max"))
    asyncio.run(check("claude", "default", "max"))
    asyncio.run(check("codex", None, "persistent"))
    asyncio.run(check("antigravity", "brisk", "high"))
    asyncio.run(check("local", "gemma-4", "on"))
    # Unlisted model with a valid word is allowed through.
    asyncio.run(check("claude", "claude-unlisted", "turbo"))

    # Refused levels name the levels the model actually has.
    with pytest.raises(HygProblem, match="low, medium, high, xhigh, max"):
        asyncio.run(check("claude", "opus", "ultra"))
    with pytest.raises(HygProblem, match="low, medium, high, max"):
        asyncio.run(check("claude", "claude-opus-4-6", "xhigh"))
    with pytest.raises(HygProblem, match="low, medium, high, xhigh, max"):
        asyncio.run(check("codex", "gpt-6-luna", "persistent"))
    with pytest.raises(HygProblem, match="low, medium, high"):
        asyncio.run(check("antigravity", "brisk", "xhigh"))
    with pytest.raises(HygProblem, match="none, on"):
        asyncio.run(check("local", "gemma-4", "high"))

    # Models with no thinking levels refuse any `--effort`.
    for agent, model in (
        ("claude", "claude-haiku-4-5"),
        ("codex", "gpt-plain"),
        ("antigravity", "orchestrator"),
        ("local", "flint"),
    ):
        with pytest.raises(HygProblem, match="effort levels"):
            asyncio.run(check(agent, model, "low"))

    # Unlisted model still rejects a non-word.
    with pytest.raises(HygProblem, match="Invalid effort"):
        asyncio.run(check("claude", "claude-unlisted", "NOT VALID"))

    # End-to-end `hyg_commands.begin` creates a session with `max` and refuses `ultra` before creating one.
    folder = tmp_path / "work"
    folder.mkdir()

    class _QuietScreen:
        def dim(self, text: str) -> str:
            return text

        def say(self, *_: Any, **__: Any) -> None:
            pass

    _, good_args, _ = hyg_main.read(["-C", str(folder), "-a", "claude", "--effort", "max", "--json", "hi"])
    session = asyncio.run(hyg_commands.begin(hyg_commands.Desk(bridge, _QuietScreen(), None, good_args)))  # type: ignore[arg-type]
    assert session["reasoning_effort"] == "max"

    _, bad_args, _ = hyg_main.read(["-C", str(folder), "-a", "claude", "--effort", "ultra", "--json", "hi"])
    with pytest.raises(HygProblem, match="low, medium, high, xhigh, max"):
        asyncio.run(hyg_commands.begin(hyg_commands.Desk(bridge, _QuietScreen(), None, bad_args)))  # type: ignore[arg-type]

    _, bad_go_args, _ = hyg_main.read(["go", "-C", str(folder), "--effort", "ultra", "--json", "next"])
    with pytest.raises(HygProblem, match="low, medium, high, xhigh, max"):
        asyncio.run(hyg_commands.go(hyg_commands.Desk(bridge, _QuietScreen(), None, bad_go_args)))  # type: ignore[arg-type]


def test_hyg_validates_default_local_model_when_none_loaded(mac: Mac, tmp_path: Path) -> None:
    mac.install("claude")
    mac.becomes("claude", "ready")

    class _QuietScreen:
        def dim(self, text: str) -> str:
            return text

        def bold(self, text: str) -> str:
            return text

        def say(self, *_: Any, **__: Any) -> None:
            pass

    models = [
        {
            "id": "gemma-4",
            "display_name": "Gemma 4",
            "engine": "mlx",
            "loaded": False,
            "state": "ready",
            "fit": "yes",
            "uses_tools": True,
            "thinks": True,
            "size_bytes": 5_000_000_000,
            "efforts": ["none", "on"],
        },
        {
            "id": "flint",
            "display_name": "Flint",
            "engine": "mlx",
            "loaded": False,
            "state": "ready",
            "fit": "yes",
            "uses_tools": True,
            "thinks": False,
            "size_bytes": 10_000_000_000,
            "efforts": [],
        },
        {
            "id": "muse-unpopulated",
            "display_name": "Muse Glimmer",
            "engine": "mlx",
            "loaded": False,
            "state": "ready",
            "fit": "yes",
            "uses_tools": True,
            "thinks": True,
            "size_bytes": 1_000_000_000,
            "efforts": [],
        },
    ]

    # When `default_model` in `/api/settings` is Gemma 4, both `begin` and `go -a mac` validate against it.
    bridge_gemma = _BridgeMac(mac.helper, local_models=models, settings={"default_model": "gemma-4"})
    folder_begin = tmp_path / "begin-work"
    folder_begin.mkdir()
    _, bad_begin, _ = hyg_main.read(["-C", str(folder_begin), "-a", "mac", "--effort", "ultra", "--json", "hi"])
    with pytest.raises(HygProblem, match="none, on"):
        asyncio.run(hyg_commands.begin(hyg_commands.Desk(bridge_gemma, _QuietScreen(), None, bad_begin)))  # type: ignore[arg-type]

    _, ok_begin, _ = hyg_main.read(["-C", str(folder_begin), "-a", "mac", "--effort", "on", "--json", "hi"])
    created = asyncio.run(hyg_commands.begin(hyg_commands.Desk(bridge_gemma, _QuietScreen(), None, ok_begin)))  # type: ignore[arg-type]
    assert created["reasoning_effort"] == "on"

    # Switching an existing Claude session to `mac` validates against the default local model.
    folder_go = tmp_path / "go-work"
    folder_go.mkdir()
    _, claude_args, _ = hyg_main.read(["-C", str(folder_go), "-a", "claude", "--json", "hi"])
    asyncio.run(hyg_commands.begin(hyg_commands.Desk(bridge_gemma, _QuietScreen(), None, claude_args)))  # type: ignore[arg-type]
    _, go_gemma_bad, _ = hyg_main.read(["go", "-C", str(folder_go), "-a", "mac", "--effort", "ultra", "--json", "next"])
    with pytest.raises(HygProblem, match="none, on"):
        asyncio.run(hyg_commands.go(hyg_commands.Desk(bridge_gemma, _QuietScreen(), None, go_gemma_bad)))  # type: ignore[arg-type]

    # When `default_model` is not installed, both `begin` and `go` fall back to Flint even with a prior local session.
    bridge_flint = _BridgeMac(mac.helper, local_models=models, settings={"default_model": "missing"})
    with pytest.raises(HygProblem, match="effort levels"):
        asyncio.run(hyg_commands.begin(hyg_commands.Desk(bridge_flint, _QuietScreen(), None, bad_begin)))  # type: ignore[arg-type]
    with pytest.raises(HygProblem, match="effort levels"):
        asyncio.run(hyg_commands.go(hyg_commands.Desk(bridge_flint, _QuietScreen(), None, go_gemma_bad)))  # type: ignore[arg-type]

    # Tool-capable ready models take precedence over larger non-tool models, matching `LocalModels.default_model`.
    non_tool_flint = [{**m, "uses_tools": False} if m["id"] == "flint" else m for m in models]
    bridge_tools = _BridgeMac(mac.helper, local_models=non_tool_flint, settings={"default_model": "missing"})
    with pytest.raises(HygProblem, match="none, on"):
        asyncio.run(hyg_commands.check_effort(bridge_tools, "local", None, "ultra"))  # type: ignore[arg-type]

    # A local thinking model whose `efforts` are not yet populated does not falsely reject valid words.
    asyncio.run(hyg_commands.check_effort(bridge_gemma, "local", "muse-unpopulated", "high"))  # type: ignore[arg-type]
    with pytest.raises(HygProblem, match="Invalid effort"):
        asyncio.run(hyg_commands.check_effort(bridge_gemma, "local", "muse-unpopulated", "NOT VALID"))  # type: ignore[arg-type]

    # Explicit `-a mac` and `_default_local_model` agree on tight fallback and skip non-ready defaults.
    tight_only = [
        {
            "id": "tight-8b",
            "display_name": "Tight 8B",
            "engine": "mlx",
            "loaded": False,
            "state": "ready",
            "fit": "tight",
            "uses_tools": True,
            "thinks": True,
            "size_bytes": 5_000_000_000,
            "efforts": ["low", "high"],
        }
    ]
    bridge_tight = _BridgeMac(mac.helper, local_models=tight_only, settings={"default_model": "missing"})
    assert asyncio.run(hyg_commands.choose_worker(bridge_tight, "local", None, [])) == ("local", "tight-8b")  # type: ignore[arg-type]
    with pytest.raises(HygProblem, match="low, high"):
        asyncio.run(hyg_commands.check_effort(bridge_tight, "local", None, "ultra"))  # type: ignore[arg-type]

    too_large_default = [
        {
            "id": "too-big",
            "display_name": "Too Big",
            "engine": "mlx",
            "loaded": False,
            "state": "too_large",
            "fit": "no",
            "uses_tools": True,
            "thinks": False,
            "size_bytes": 99_000_000_000,
            "efforts": [],
        },
        *models,
    ]
    bridge_big = _BridgeMac(mac.helper, local_models=too_large_default, settings={"default_model": "too-big"})
    assert asyncio.run(hyg_commands.choose_worker(bridge_big, "local", None, [])) == ("local", "flint")  # type: ignore[arg-type]
    with pytest.raises(HygProblem, match="effort levels"):
        asyncio.run(hyg_commands.check_effort(bridge_big, "local", None, "ultra"))  # type: ignore[arg-type]
