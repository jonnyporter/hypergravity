"""Tests for bench/ahead.py, bench/ahead_helper.py and bench/ahead_tasks.py without a real model."""

from __future__ import annotations

import json
import shlex
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest
import starlette

BENCH = Path(__file__).resolve().parents[2] / "bench"
SUPPORT = Path(__file__).resolve().parent / "support"
for _folder in (str(BENCH), str(SUPPORT)):
    if _folder not in sys.path:
        sys.path.insert(0, _folder)

import ahead  # noqa: E402
import ahead_helper  # noqa: E402
import ahead_tasks  # noqa: E402
from fake_lmstudio import FakeLMStudio  # noqa: E402
from hypergravity_server import agent, instructions  # noqa: E402

STARLETTE_DIR = Path(starlette.__file__).resolve().parent


def _copy_clean_starlette(dst: Path) -> Path:
    dst.mkdir(parents=True, exist_ok=True)
    shutil.copytree(STARLETTE_DIR, dst / "starlette", ignore=ahead._COPY_IGNORE)
    return dst


# --- Planting and refusal -----------------------------------------------------------------------


def test_planting_replaces_every_fault_and_refuses_zero_or_multiple_matches(tmp_path: Path) -> None:
    project = _copy_clean_starlette(tmp_path / "good")
    ahead_tasks.plant_all(project)

    # Planting a second time fails because every fault target is already replaced.
    with pytest.raises(ahead_tasks.PlantError, match="gzip_size"):
        ahead_tasks.plant_all(project)

    # Zero matches in a custom fault reports which task failed.
    missing_task = ahead_tasks.Task(
        name="missing_spot",
        kind="fault",
        faults=(ahead_tasks.Fault("starlette/background.py", "NOT_IN_FILE_AT_ALL", "x"),),
        check="pass",
        request="fix",
    )
    with pytest.raises(ahead_tasks.PlantError, match="missing_spot"):
        ahead_tasks.plant_all(project, [missing_task])

    # Missing file also reports which task failed.
    no_file_task = ahead_tasks.Task(
        name="missing_file",
        kind="fault",
        faults=(ahead_tasks.Fault("starlette/does_not_exist.py", "a", "b"),),
        check="pass",
        request="fix",
    )
    with pytest.raises(ahead_tasks.PlantError, match="missing_file"):
        ahead_tasks.plant_all(project, [no_file_task])

    # More than one match is also refused.
    dup_dir = tmp_path / "dup"
    (dup_dir / "pkg").mkdir(parents=True)
    (dup_dir / "pkg/mod.py").write_text("x = 1\nx = 1\n", encoding="utf-8")
    dup_task = ahead_tasks.Task(
        name="two_spots",
        kind="fault",
        faults=(ahead_tasks.Fault("pkg/mod.py", "x = 1", "x = 2"),),
        check="pass",
        request="fix",
    )
    with pytest.raises(ahead_tasks.PlantError, match="two_spots"):
        ahead_tasks.plant_all(dup_dir, [dup_task])


# --- All eight checks on installed starlette ----------------------------------------------------


def test_all_eight_checks_against_installed_starlette(tmp_path: Path) -> None:
    assert len(ahead_tasks.TASKS) == 8
    fault_tasks = [t for t in ahead_tasks.TASKS if t.kind == "fault"]
    change_tasks = [t for t in ahead_tasks.TASKS if t.kind == "change"]
    question_tasks = [t for t in ahead_tasks.TASKS if t.kind == "question"]
    assert (len(fault_tasks), len(change_tasks), len(question_tasks)) == (5, 2, 1)
    assert len({t.faults[0].path for t in fault_tasks}) == 5

    clean = _copy_clean_starlette(tmp_path / "clean")
    planted = ahead.make_project(STARLETTE_DIR, tmp_path / "planted", ahead_tasks.TASKS)
    verify = tmp_path / "verify"

    # Fault checks: fail on planted, pass on clean, and pass when only that fault is mended.
    for task in fault_tasks:
        ok_planted, out_planted = ahead.run_check(task, planted, verify, sys.executable)
        assert not ok_planted, f"{task.name} unexpectedly passed on planted project"
        assert "expected" in out_planted.lower(), f"{task.name} did not report expected vs got: {out_planted}"

        ok_clean, out_clean = ahead.run_check(task, clean, verify, sys.executable)
        assert ok_clean, f"{task.name} failed on clean starlette: {out_clean}"

        # Unplant only this task's fault while all other faults stay planted.
        only_others = _copy_clean_starlette(tmp_path / f"only_{task.name}")
        others = [other for other in ahead_tasks.TASKS if other.name != task.name]
        ahead_tasks.plant_all(only_others, others)
        ok_isolated, out_isolated = ahead.run_check(task, only_others, verify, sys.executable)
        assert ok_isolated, f"{task.name} broken by another task's fault: {out_isolated}"

    # Change checks: fail before on both clean and planted starlette because the new argument is missing.
    from starlette.applications import Starlette
    from starlette.middleware.exceptions import ExceptionMiddleware
    from starlette.routing import Router

    assert hasattr(Starlette, "add_route") and hasattr(Router, "add_route")
    assert hasattr(ExceptionMiddleware, "http_exception")
    for task in change_tasks:
        ok_clean, out_clean = ahead.run_check(task, clean, verify, sys.executable)
        ok_planted, out_planted = ahead.run_check(task, planted, verify, sys.executable)
        assert not ok_clean, f"{task.name} unexpectedly passed before change on clean starlette"
        assert not ok_planted, f"{task.name} unexpectedly passed before change on planted starlette"
        assert "AttributeError" not in out_clean and "ImportError" not in out_clean, out_clean
        assert "AttributeError" not in out_planted and "ImportError" not in out_planted, out_planted

    # Question check: fails with missing/partial answer and passes when both function and file stand in answer.
    q_task = question_tasks[0]
    ok_empty, _ = ahead.run_check(q_task, planted, verify, sys.executable, answer="")
    ok_only_fn, _ = ahead.run_check(q_task, planted, verify, sys.executable, answer="replace_params")
    ok_only_file, _ = ahead.run_check(q_task, planted, verify, sys.executable, answer="starlette/routing.py")
    ok_right, out_right = ahead.run_check(
        q_task, planted, verify, sys.executable, answer="The function is replace_params in starlette/routing.py."
    )
    assert not ok_empty
    assert not ok_only_fn
    assert not ok_only_file
    assert ok_right, f"{q_task.name} failed on right answer: {out_right}"

    # A tampered check file in work_dir is overwritten before running the check.
    tampered = _copy_clean_starlette(tmp_path / "tampered")
    ahead_tasks.plant_all(tampered)
    (tampered / f"check_{fault_tasks[0].name}.py").write_text("import sys; sys.exit(0)\n", encoding="utf-8")
    ok_tampered, _ = ahead.run_check(fault_tasks[0], tampered, verify, sys.executable)
    assert not ok_tampered


# --- Order, skipping finished lines, and table --------------------------------------------------


def test_order_alternates_between_tasks() -> None:
    order = ahead.plan_order(["t0", "t1", "t2", "t3"], ["today", "known"])
    assert order == [
        ("t0", "today"), ("t0", "known"),
        ("t1", "known"), ("t1", "today"),
        ("t2", "today"), ("t2", "known"),
        ("t3", "known"), ("t3", "today"),
    ]
    single = ahead.plan_order(["t0", "t1"], ["known"])
    assert single == [("t0", "known"), ("t1", "known")]


async def test_finished_line_is_not_run_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    out = tmp_path / "out"
    out.mkdir()
    ahead.append_result(
        out / "results.jsonl",
        {
            "way": "today",
            "task": "gzip_size",
            "right": True,
            "seconds": 12.3,
            "first_word_seconds": 1.1,
            "steps": 3,
            "tokens_read": 4000,
            "read_seconds": 0.8,
            "tokens_written": 200,
            "write_seconds": 2.0,
            "tokens_guessed": 10,
            "tools": {"read_file": 1, "edit_file": 1},
            "ended": "completed",
            "answer": "Fixed gzip size check.",
        },
    )
    ahead.append_result(
        out / "results.jsonl",
        {
            "way": "known",
            "task": "gzip_size",
            "right": True,
            "seconds": 6.5,
            "first_word_seconds": 0.4,
            "steps": 2,
            "tokens_read": 300,
            "read_seconds": 0.1,
            "tokens_written": 150,
            "write_seconds": 1.5,
            "tokens_guessed": 20,
            "tools": {"edit_file": 1},
            "ended": "completed",
            "answer": "Fixed gzip size check.",
        },
    )

    def must_not_start(*_: Any, **__: Any) -> Any:
        raise AssertionError("helper must not start when every requested line is already finished")

    monkeypatch.setattr(ahead, "start_helper", must_not_start)
    rows = await ahead.run_trial(
        "any-model",
        STARLETTE_DIR,
        out,
        ways=["today", "known"],
        tasks=[ahead_tasks.TASKS_BY_NAME["gzip_size"]],
        most=8000,
        python=sys.executable,
    )
    assert len(rows) == 2
    assert ahead.finished_pairs(rows) == {("today", "gzip_size"), ("known", "gzip_size")}


def test_table_from_made_up_lines() -> None:
    rows = [
        {
            "way": "today", "task": "gzip_size", "right": True,
            "seconds": 18.4, "first_word_seconds": 1.5, "steps": 4,
            "tokens_read": 12000, "read_seconds": 2.0, "tokens_written": 320, "write_seconds": 4.0,
            "tokens_guessed": 40, "tools": {"read_file": 2, "edit_file": 1},
            "ended": "completed", "answer": "done",
        },
        {
            "way": "known", "task": "gzip_size", "right": True,
            "seconds": 9.2, "first_word_seconds": 0.6, "steps": 2,
            "tokens_read": 1000, "read_seconds": 0.3, "tokens_written": 210, "write_seconds": 2.5,
            "tokens_guessed": 50, "tools": {"edit_file": 1},
            "ended": "completed", "answer": "done",
        },
        {
            "way": "today", "task": "trusted_host", "right": False,
            "seconds": 25.0, "first_word_seconds": 2.0, "steps": 5,
            "tokens_read": 15000, "read_seconds": 2.5, "tokens_written": 400, "write_seconds": 5.0,
            "tokens_guessed": 30, "tools": {"search_files": 2, "read_file": 2},
            "ended": "completed", "answer": "unsure",
        },
        {
            "way": "known", "task": "trusted_host", "right": True,
            "seconds": 11.3, "first_word_seconds": 0.7, "steps": 3,
            "tokens_read": 1500, "read_seconds": 0.4, "tokens_written": 250, "write_seconds": 3.0,
            "tokens_guessed": 60, "tools": {"edit_file": 1, "run_command": 1},
            "ended": "completed", "answer": "fixed",
        },
    ]
    rendered = ahead.format_table(rows, ["gzip_size", "trusted_host"], ["today", "known"])
    assert rendered == ahead.format_table(rows)
    lines = rendered.splitlines()
    assert "| Task | today ok | known ok | today s | known s |" in lines[0]
    assert "| gzip_size | yes | yes | 18.4 | 9.2 | 1.5 | 0.6 | 4 | 2 | 12000 | 1000 | 320 | 210 | 3 | 1 |" in rendered
    assert "| trusted_host | no | yes | 25.0 | 11.3 | 2.0 | 0.7 | 5 | 3 | 15000 | 1500 | 400 | 250 | 4 | 2 |" in rendered
    assert "| Sum | 1/2 | 2/2 | 43.4 | 20.5 | 3.5 | 1.3 | 9 | 5 | 27000 | 2500 | 720 | 460 | 7 | 3 |" in rendered
    assert "Right: today 1/2, known 2/2" in rendered


# --- ahead_helper.py ----------------------------------------------------------------------------


def test_ahead_helper_adds_text_only_when_env_is_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    proj = home / "proj"
    (proj / ".git").mkdir(parents=True)
    (proj / "AGENTS.md").write_text("Keep functions short.", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(instructions, "of_project", ahead_helper._ORIGINAL)
    monkeypatch.setattr(agent.instructions, "of_project", ahead_helper._ORIGINAL)

    # Without AHEAD_TEXT, nothing changes.
    assert not ahead_helper.install({})
    plain = instructions.of_project(str(proj), room=32768)
    assert "Keep functions short." in plain.text
    assert "<project_files>" not in plain.text
    assert instructions.of_project is ahead_helper._ORIGINAL

    # With AHEAD_TEXT, the file's text is added below existing instructions.
    extra_file = tmp_path / "project.txt"
    extra_file.write_text("<project_files>\n=== a.py ===\nx = 1\n</project_files>", encoding="utf-8")
    assert ahead_helper.install({"AHEAD_TEXT": str(extra_file)})
    added = agent.instructions.of_project(str(proj), room=32768)
    assert "Keep functions short." in added.text
    assert "<project_files>" in added.text
    assert added.text.index("Keep functions short.") < added.text.index("<project_files>")
    assert added.files == plain.files

    # Also works in a project without AGENTS.md.
    bare = home / "bare"
    (bare / ".git").mkdir(parents=True)
    bare_out = instructions.of_project(str(bare), room=32768)
    assert bare_out.text == extra_file.read_text(encoding="utf-8")

    # Removing the file makes of_project return the base instructions again.
    extra_file.unlink()
    assert instructions.of_project(str(proj), room=32768) == plain


# --- Whole run of one task with both ways using the fake model server ---------------------------


def test_whole_run_of_one_task_with_both_ways(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    state_path = tmp_path / "fake_state.json"
    fake_lms_script = SUPPORT / "fake_lms.py"
    lms_wrapper = tmp_path / "lms"
    lms_wrapper.write_text(
        "#!/bin/sh\n"
        f"exec {shlex.quote(sys.executable)} {shlex.quote(str(fake_lms_script))} \"$@\"\n",
        encoding="utf-8",
    )
    lms_wrapper.chmod(0o755)

    empty_engines = tmp_path / "no_engines"
    empty_engines.mkdir()

    fake = FakeLMStudio(state_path=state_path, port=0, delay=0.0)
    fake.start()
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["scripts"] = {
            "Say OK.": [{"content": "OK."}],
            "check_trusted_host.py": [
                {
                    "reasoning": "Run the failing check first.",
                    "tools": [{"name": "run_command", "arguments": {"command": "python3 check_trusted_host.py"}}],
                },
                {
                    "reasoning": "Fix the off-by-one slice in trustedhost.py.",
                    "tools": [
                        {
                            "name": "edit_file",
                            "arguments": {
                                "path": "starlette/middleware/trustedhost.py",
                                "old_text": "host.endswith(pattern[2:])",
                                "new_text": "host.endswith(pattern[1:])",
                            },
                        }
                    ],
                },
                {
                    "reasoning": "Verify the check now passes.",
                    "tools": [{"name": "run_command", "arguments": {"command": "python3 check_trusted_host.py"}}],
                },
                {
                    "content": "TrustedHostMiddleware sliced wildcard host patterns from index 2 instead of 1.",
                },
            ],
        }
        state_path.write_text(json.dumps(state), encoding="utf-8")

        monkeypatch.setenv("HYPERGRAVITY_ENGINES", str(empty_engines))
        monkeypatch.setenv("HYPERGRAVITY_LM_STUDIO_URL", fake.url)
        monkeypatch.setenv("HYPERGRAVITY_LMS_BIN", str(lms_wrapper))
        monkeypatch.setenv("FAKE_LMS_STATE", str(state_path))
        monkeypatch.setenv("FAKE_LMS_DELAY", "0")

        out_dir = tmp_path / "trial"
        rc = ahead.main(
            [
                "muse-glimmer",
                "--package", str(STARLETTE_DIR),
                "--out", str(out_dir),
                "--ways", "today,known",
                "--tasks", "trusted_host",
                "--most", "6000",
                "--python", sys.executable,
            ]
        )
        assert rc == 0
        stdout = capsys.readouterr().out
        assert "Right: today 1/1, known 1/1" in stdout

        rows = ahead.load_results(out_dir / "results.jsonl")
        assert len(rows) == 2
        assert [row["way"] for row in rows] == ["today", "known"]
        expected_keys = {
            "way", "task", "right", "seconds", "first_word_seconds", "steps",
            "tokens_read", "read_seconds", "tokens_written", "write_seconds",
            "tokens_guessed", "tools", "ended", "answer",
        }
        for row in rows:
            assert set(row) == expected_keys
            assert row["task"] == "trusted_host"
            assert row["right"] is True
            assert row["steps"] == 4
            assert row["tools"] == {"run_command": 2, "edit_file": 1}
            assert row["ended"] == "completed"
            assert row["seconds"] > 0
            assert row["first_word_seconds"] is not None
            assert "TrustedHostMiddleware" in row["answer"]

        # Verify the sandboxed python3 shim ran check_trusted_host.py before and after the edit.
        tool_outputs = [
            msg["content"]
            for req in fake.requests
            for msg in req.get("messages", [])
            if msg.get("role") == "tool" and isinstance(msg.get("content"), str)
        ]
        assert any("badexample.com: expected status 400, got 200" in out for out in tool_outputs)
        assert any("exit_code: 0" in out and "\nok" in out for out in tool_outputs)
        assert (out_dir / "helper" / "config.json").is_file()
        assert (out_dir / "helper" / "helper.db").is_file()
        assert (out_dir / "project" / ".git").is_dir()

        # Verify project text was included for `known` and absent for `today`.
        user_prompts = [
            msg["content"]
            for req in fake.requests
            for msg in req.get("messages", [])
            if msg.get("role") == "user" and isinstance(msg.get("content"), str)
        ]
        today_prompts = [p for p in user_prompts if "check_trusted_host.py" in p and "<project_files>" not in p]
        known_prompts = [p for p in user_prompts if "check_trusted_host.py" in p and "<project_files>" in p]
        warm_prompts = [p for p in user_prompts if "Say OK." in p and "<project_files>" in p]
        assert today_prompts
        assert known_prompts
        assert warm_prompts

        # Running a second time with the same --out skips both finished lines.
        before_count = len(fake.requests)
        rc2 = ahead.main(
            [
                "muse-glimmer",
                "--package", str(STARLETTE_DIR),
                "--out", str(out_dir),
                "--ways", "today,known",
                "--tasks", "trusted_host",
                "--most", "6000",
                "--python", sys.executable,
            ]
        )
        assert rc2 == 0
        assert len(fake.requests) == before_count
    finally:
        fake.stop()
