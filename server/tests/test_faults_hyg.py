"""Tests for mended faults of `hyg`."""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from support.fake_lmstudio import FakeLMStudio

from hypergravity_server.config import ServerConfig
from hypergravity_server.db import Database
from hypergravity_server.hyg import commands, files, follow, mac, screen, words, work
from hypergravity_server.hyg.__main__ import _Parser
from hypergravity_server.hyg.mac import HygProblem
from hypergravity_server.localmodels.library import Library
from hypergravity_server.localmodels.service import Installed, LocalModels
from hypergravity_server.main import create_app


class FakeMac:
    """Answers HTTP and WebSocket calls in memory for unit tests."""

    def __init__(self, responses: dict[str, Any]) -> None:
        self.responses = responses
        self.sent: list[str] = []

    async def get(self, path: str, **_: Any) -> Any:
        found = self.responses[path]
        if isinstance(found, BaseException):
            raise found
        return found() if callable(found) else found

    @asynccontextmanager
    async def live(self, session_id: str) -> AsyncIterator[Any]:
        mac_self = self

        class Live:
            async def send(self, raw: str) -> None:
                mac_self.sent.append(raw)

        yield Live()


def _status_payload(**overrides: Any) -> dict[str, Any]:
    return {
        "hostname": "Mac",
        "server_id": "s",
        "lan_url": "http://127.0.0.1:8765",
        "tailscale_url": None,
        "wormhole_url": None,
        "wormhole_connected": False,
        "lm_studio_online": False,
        "loaded_models": [],
        "default_workspace": "/tmp",
        "memory_total_gb": 36.0,
        "memory_used_gb": 17.4,
        "memory_available_gb": 18.6,
        "swap_used_gb": 0.0,
        "model": None,
        "last_model": None,
        **overrides,
    }


def _desk(
    fake_mac: Any,
    args: argparse.Namespace | None = None,
) -> tuple[commands.Desk, io.StringIO, io.StringIO]:
    out, err = io.StringIO(), io.StringIO()
    desk = commands.Desk(fake_mac, screen.Screen(out, err), None, args or argparse.Namespace())
    return desk, out, err


# --------------------------------------------------------------------- Fault 1


@pytest.mark.parametrize(
    ("titles", "expected"),
    [
        (["Plums", "Pears"], "“Plums” and “Pears” are using the loaded model and will stop. Continue?"),
        (["Plums", "Pears", "Figs"], "“Plums”, “Pears”, and “Figs” are using the loaded model and will stop. Continue?"),
        (
            ["Plums", "Pears", "Figs", "Apples"],
            "“Plums”, “Pears”, “Figs”, and 1 more are using the loaded model and will stop. Continue?",
        ),
        (
            ["Plums", "Pears", "Figs", "Apples", "Dates"],
            "“Plums”, “Pears”, “Figs”, and 2 more are using the loaded model and will stop. Continue?",
        ),
    ],
)
async def test_spare_the_work_names_up_to_three_sessions(titles: list[str], expected: str) -> None:
    asked: list[str] = []

    class Desk:
        async def sessions(self) -> list[dict[str, Any]]:
            return [
                *({"title": title, "is_active": True, "agent_id": "local"} for title in titles),
                {"title": "Idle local", "is_active": False, "agent_id": "local"},
                {"title": "Active Claude", "is_active": True, "agent_id": "claude"},
            ]

        async def confirm(self, question: str) -> bool:
            asked.append(question)
            return False

    with pytest.raises(HygProblem, match="Nothing was changed"):
        await commands._spare_the_work(Desk())  # type: ignore[arg-type]
    assert asked == [expected]


async def test_spare_the_work_continues_when_confirmed() -> None:
    asked: list[str] = []

    class Desk:
        async def sessions(self) -> list[dict[str, Any]]:
            return [{"title": title, "is_active": True, "agent_id": "local"} for title in ("One", "Two")]

        async def confirm(self, question: str) -> bool:
            asked.append(question)
            return True

    await commands._spare_the_work(Desk())  # type: ignore[arg-type]
    assert asked == ["“One” and “Two” are using the loaded model and will stop. Continue?"]


# --------------------------------------------------------------------- Fault 2


async def test_status_reports_own_engine_when_lm_studio_is_off() -> None:
    fake = FakeMac(
        {
            "/api/status": _status_payload(lm_studio_online=False, loaded_models=[]),
            "/api/models": {"models": [], "engines": {"llama": {"there": True, "line": None}}},
            "/api/models/settings": {"run_with": "own"},
            "/api/sessions": {"sessions": []},
        }
    )
    desk, out, _ = _desk(fake)
    assert await commands.status(desk) == commands.DONE
    text = out.getvalue()
    assert "Models on this Mac run in Hypergravity." in text
    assert "No model loaded." in text
    assert "LM Studio" not in text
    assert "can’t run" not in text


async def test_status_reports_loaded_model_with_own_engine_and_lm_studio_off() -> None:
    fake = FakeMac(
        {
            "/api/status": _status_payload(
                lm_studio_online=False,
                loaded_models=["qwen3"],
                model_memory_gb=17.4,
                model={"model_id": "qwen3", "display_name": "Qwen 3", "engine": "mlx", "state": "loaded"},
            ),
            "/api/models": {
                "models": [{"id": "qwen3", "display_name": "Qwen 3"}],
                "engines": {"mlx": {"there": True, "line": None}},
            },
            "/api/models/settings": {"run_with": "own"},
            "/api/sessions": {"sessions": []},
        }
    )
    desk, out, _ = _desk(fake)
    assert await commands.status(desk) == commands.DONE
    text = out.getvalue()
    assert "Models on this Mac run in Hypergravity." in text
    assert "Qwen 3 loaded, 17.4 GB in memory." in text
    assert "LM Studio" not in text


async def test_status_reports_lm_studio_setting_and_loaded_state() -> None:
    offline = FakeMac(
        {
            "/api/status": _status_payload(lm_studio_online=False, loaded_models=[]),
            "/api/models": {"models": [], "engines": {"llama": {"there": True, "line": None}}},
            "/api/models/settings": {"run_with": "lmstudio"},
            "/api/sessions": {"sessions": []},
        }
    )
    desk, out, _ = _desk(offline)
    assert await commands.status(desk) == commands.DONE
    text = out.getvalue()
    assert "Models on this computer run in LM Studio, which isn’t responding." in text
    assert "No model loaded." in text

    online = FakeMac(
        {
            "/api/status": _status_payload(
                lm_studio_online=True,
                loaded_models=["qwen3"],
                model={"model_id": "qwen3", "display_name": "Qwen 3", "engine": "lmstudio", "state": "loaded"},
            ),
            "/api/models": {
                "models": [{"id": "qwen3", "display_name": "Qwen 3"}],
                "engines": {"llama": {"there": True, "line": None}},
            },
            "/api/models/settings": {"run_with": "lmstudio"},
            "/api/sessions": {"sessions": []},
        }
    )
    desk2, out2, _ = _desk(online)
    assert await commands.status(desk2) == commands.DONE
    text2 = out2.getvalue()
    assert "Models on this computer run in LM Studio." in text2
    assert "Qwen 3 loaded." in text2


async def test_status_handles_helper_without_model_settings_route() -> None:
    fake = FakeMac(
        {
            "/api/status": _status_payload(lm_studio_online=True, loaded_models=[]),
            "/api/models": {"models": []},
            "/api/sessions": {"sessions": []},
        }
    )
    desk, out, _ = _desk(fake)
    assert await commands.status(desk) == commands.DONE
    text = out.getvalue()
    assert "Models on this computer run in LM Studio." in text
    assert "No model loaded." in text


async def test_status_checks_usable_engines_and_surfaces_settings_errors() -> None:
    no_usable_own = FakeMac(
        {
            "/api/status": _status_payload(lm_studio_online=False, loaded_models=[]),
            "/api/models": {
                "models": [],
                "engines": {
                    "llama": {"there": False, "line": "Required component isn’t installed"},
                    "mlx": {"there": False, "line": "MLX models need macOS 26.2 or newer"},
                },
            },
            "/api/models/settings": {"run_with": "own"},
            "/api/sessions": {"sessions": []},
        }
    )
    desk, out, _ = _desk(no_usable_own)
    assert await commands.status(desk) == commands.DONE
    text = out.getvalue()
    assert "Hypergravity" not in text
    assert "Models on this computer run in LM Studio, which isn’t responding." in text
    assert "No model loaded." in text

    timed_out = FakeMac(
        {
            "/api/status": _status_payload(lm_studio_online=True, loaded_models=[]),
            "/api/models": {"models": [], "engines": {"llama": {"there": True, "line": None}}},
            "/api/models/settings": HygProblem("Hypergravity timed out."),
            "/api/sessions": {"sessions": []},
        }
    )
    desk2, _, _ = _desk(timed_out)
    with pytest.raises(HygProblem, match="timed out"):
        await commands.status(desk2)


async def test_status_reads_run_with_over_real_local_models_routes(tmp_path: Path) -> None:
    program = tmp_path / "llama-server"
    program.write_text("")
    installed = Installed(llama=program)
    library = Library(
        tmp_path / "settings",
        home=tmp_path / "home",
        env={},
        use_spotlight=False,
        engines=installed.for_library(),
    )
    models = LocalModels(library, installed, base_url="http://127.0.0.1:9")
    config = ServerConfig(
        token="t" * 32,
        port=18785,
        lm_studio_url="http://127.0.0.1:9",
        default_model="one",
        default_workspace=str(tmp_path),
        server_id="s",
    )
    app = create_app(
        config=config,
        db=Database(tmp_path / "s.db"),
        lmstudio=models,
        enable_mdns=False,
        enable_wormhole=False,
    )
    headers = {"Authorization": f"Bearer {'t' * 32}"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://mac",
        headers=headers,
    ) as client:
        helper = mac.Mac("http://mac", "t" * 32, client=client)
        async with app.router.lifespan_context(app):
            desk, out, _ = _desk(helper)
            assert await commands.status(desk) == commands.DONE
            own_text = out.getvalue()
            assert "Models on this Mac run in Hypergravity." in own_text
            assert "No model loaded." in own_text
            assert "LM Studio" not in own_text

            await helper.patch("/api/models/settings", {"run_with": "lmstudio"})
            desk2, out2, _ = _desk(helper)
            assert await commands.status(desk2) == commands.DONE
            offline_text = out2.getvalue()
            assert "Models on this computer run in LM Studio, which isn’t responding." in offline_text
            assert "No model loaded." in offline_text

            lms_state = tmp_path / "lms.json"
            lms_state.write_text(json.dumps({"models": [], "loaded": []}))
            with FakeLMStudio(state_path=lms_state, port=0) as fake_lms:
                models.base_url = fake_lms.url
                desk3, out3, _ = _desk(helper)
                assert await commands.status(desk3) == commands.DONE
                online_text = out3.getvalue()
                assert "Models on this computer run in LM Studio." in online_text
                assert "No model loaded." in online_text


# --------------------------------------------------------------------- Fault 4


async def test_denied_steps_say_denied_and_keep_remote_answer_notice() -> None:
    def step(name: str, output: str, **args: Any) -> str:
        return str(
            words.step_of(
                {
                    "name": name,
                    "status": "rejected",
                    "output": output,
                    "arguments_json": json.dumps(args),
                }
            )
        )

    assert step("run_command", "Rejected by user.", command="npm test") == "Denied `npm test`"
    assert step("edit_file", "Rejected by user.", path="a/b.py") == "Denied b.py"
    assert step("run_command", "Cancelled by user.", command="npm test") == "Didn’t finish npm test, stopped"
    assert step("run_command", "Skipped due to user steering interrupt.", command="npm test") == "Didn’t run npm test, skipped"
    assert step("run_command", "Blocked: session is in 'ask' mode.", command="npm test") == "Didn’t run npm test, not allowed"

    async def waiting() -> None:
        await asyncio.sleep(60)

    out, err = io.StringIO(), io.StringIO()
    follower = follow.Follower(FakeMac({}), screen.Screen(out, err), None, "s1")  # type: ignore[arg-type]
    follower._ask("t1", waiting())
    follower._step(
        {
            "id": "t1",
            "name": "run_command",
            "status": "rejected",
            "output": "Rejected by user.",
            "arguments_json": '{"command": "npm test"}',
        }
    )
    await asyncio.gather(*follower._asking, return_exceptions=True)
    assert "Answered on another device." in err.getvalue()
    assert "Denied `npm test`" in err.getvalue()

    out2, err2 = io.StringIO(), io.StringIO()
    follower2 = follow.Follower(FakeMac({}), screen.Screen(out2, err2), None, "s2")  # type: ignore[arg-type]
    follower2._ask("t2", waiting())
    follower2._step(
        {
            "id": "t2",
            "name": "run_command",
            "status": "rejected",
            "output": "Cancelled by user.",
            "arguments_json": '{"command": "npm test"}',
        }
    )
    await asyncio.gather(*follower2._asking, return_exceptions=True)
    assert "Answered on another device." not in err2.getvalue()


# --------------------------------------------------------------------- Fault 5


def test_when_follows_mac_clock_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime(2026, 12, 25, 18, 0).astimezone()
    afternoon = now.replace(hour=16, minute=0).isoformat()
    morning = now.replace(hour=9, minute=5).isoformat()

    assert isinstance(words.uses_24_hour_clock(), bool)

    monkeypatch.setattr(words, "uses_24_hour_clock", lambda: False)
    assert words.when(afternoon, now) == "4:00 PM"
    assert words.when(morning, now) == "9:05 AM"

    monkeypatch.setattr(words, "uses_24_hour_clock", lambda: True)
    assert words.when(afternoon, now) == "16:00"
    assert words.when(morning, now) == "09:05"


def test_thought_duration_uses_minutes_and_seconds() -> None:
    out, err = io.StringIO(), io.StringIO()
    follower = follow.Follower(
        FakeMac({}),  # type: ignore[arg-type]
        screen.Screen(out, err),
        None,
        "s1",
    )
    follower._thought_since = time.monotonic() - 90.0
    follower._thought = "checking files"
    follower._end_thought()
    assert err.getvalue().strip() == "· Thought for 1 min 30 s"


async def test_thousands_commas_and_singular_units() -> None:
    failed_step = words.step_of(
        {
            "name": "run_command",
            "status": "error",
            "output": "1200 failed, 5 passed",
            "arguments_json": '{"command": "pytest"}',
        }
    )
    assert str(failed_step) == "Ran pytest, 1,200 failed"

    assert words.ending_of({"last_run": {"outcome": "turn_limit", "detail": "1"}}) == (
        "The agent stopped at its own limit of 1 step",
        False,
    )
    assert words.ending_of({"last_run": {"outcome": "turn_limit", "detail": "1200"}}) == (
        "The agent stopped at its own limit of 1,200 steps",
        False,
    )
    assert words.ending_of(
        {"last_run": {"outcome": "stopped"}, "plan_steps": [{"status": "pending"}] * 1200}
    ) == ("Stopped by you, 1,200 of 1,200 steps left", False)

    assert words.gigabytes(1200.4) == "1,200 GB"
    assert words.span(3_600_000) == "1,000 h"
    assert screen.Screen(io.StringIO(), io.StringIO()).counts(1200, 1050) == "+1,200 -1,050"

    sessions = [
        {
            "id": f"{i:04x}0000",
            "title": f"Session {i}",
            "updated_at": "2026-12-25T10:00:00Z",
            "workspace_path": "/tmp/app",
            "work": {"state": "done", "order": i, "line": "Answered", "why": "answered"},
        }
        for i in range(1215)
    ]
    fake = FakeMac({"/api/sessions": {"sessions": sessions}})
    desk, out, _ = _desk(
        fake,
        argparse.Namespace(
            project=False,
            search=None,
            later=False,
            archived=False,
            here=False,
            json=False,
            all=False,
        ),
    )
    assert await commands.ls(desk) == commands.DONE
    assert "1,200 more: hyg ls --all" in out.getvalue()

    piece = {"title": "Ship fix", "stage": "landed", "note": "In main", "landed_at": None, "clash": None}
    desk_proj, out_proj, _ = _desk(FakeMac({}), argparse.Namespace(all=False))
    work._pieces(desk_proj, "In main", [piece], more=1200)
    assert "1,200 more: hyg project --all" in out_proj.getvalue()


async def test_no_double_periods(tmp_path: Path) -> None:
    # Busy session line ending with a period in `hyg status`.
    busy_session = {
        "id": "abcd1234",
        "title": "Fix bug",
        "updated_at": "2026-12-25T10:00:00Z",
        "workspace_path": str(tmp_path),
        "is_active": True,
        "work": {"state": "working", "line": "Stopped: No."},
    }
    fake_status = FakeMac(
        {
            "/api/status": _status_payload(lm_studio_online=False, loaded_models=[]),
            "/api/models": {"models": [], "engines": {"llama": {"there": True, "line": None}}},
            "/api/models/settings": {"run_with": "own"},
            "/api/sessions": {"sessions": [busy_session]},
        }
    )
    desk, out, _ = _desk(fake_status)
    assert await commands.status(desk) == commands.DONE
    assert "Stopped: No." in out.getvalue()
    assert ".." not in out.getvalue()

    # Unloadable model whose line ends with a period in `hyg load`.
    fake_load = FakeMac(
        {
            "/api/models": {
                "models": [
                    {
                        "id": "broken",
                        "display_name": "Broken",
                        "state": "incomplete",
                        "line": "Download stopped, missing files.",
                    }
                ]
            }
        }
    )
    desk_load, _, _ = _desk(fake_load, argparse.Namespace(name=["Broken"], context=0))
    with pytest.raises(HygProblem) as exc_info:
        await commands.load(desk_load)
    assert str(exc_info.value) == "Broken can’t be loaded. Download stopped, missing files."
    assert ".." not in str(exc_info.value)

    # Active session whose title ends with a period in `hyg stop`.
    active_session = {
        "id": "abcd1234",
        "title": "Fix the bug.",
        "updated_at": "2026-12-25T10:00:00Z",
        "workspace_path": str(tmp_path),
        "is_active": True,
    }
    fake_stop = FakeMac(
        {
            "/api/sessions": {"sessions": [active_session]},
            "/api/sessions/abcd1234": {"is_active": False},
        }
    )
    desk_stop, out_stop, _ = _desk(fake_stop, argparse.Namespace(session=["abcd"]))
    assert await commands.stop(desk_stop) == commands.DONE
    assert out_stop.getvalue() == "Stopped Fix the bug.\n"
    assert ".." not in out_stop.getvalue()

    # `proof_of` when `work["line"]` ends with a period.
    work_state = {
        "state": "needs_you",
        "why": "failed",
        "line": "Stopped: No.",
        "next": {"do": "retry", "title": "Try again", "agent": None},
    }
    proven = follow.proof_of(screen.Screen(io.StringIO(), io.StringIO()), work_state)
    assert "Stopped: No. Try again: hyg go" in proven
    assert ".." not in proven

    # `_Parser.error` when argparse's message ends with a period.
    parser = _Parser(prog="hyg test", add_help=False)
    with pytest.raises(HygProblem) as parse_exc:
        parser.error("bad option.")
    assert str(parse_exc.value) == "Bad option. All commands: hyg help."
    assert ".." not in str(parse_exc.value)

    # `hyg edit` on `.` or a path ending in a dot.
    assert words.edit_is_folder(".") == ". is a folder. Open it with `hyg open .`."
    assert ".." not in words.edit_is_folder(".")
    assert words.edit_not_found("missing.") == "File not found: missing."
    assert ".." not in words.edit_not_found("missing.")
    assert words.edit_folder_not_found("/tmp/missing.") == "Folder not found: /tmp/missing."
    assert ".." not in words.edit_folder_not_found("/tmp/missing.")
    with pytest.raises(HygProblem) as edit_exc:
        files.edit(argparse.Namespace(folder=str(tmp_path), files=["."]))
    assert str(edit_exc.value) == ". is a folder. Open it with `hyg open .`."
    assert ".." not in str(edit_exc.value)
