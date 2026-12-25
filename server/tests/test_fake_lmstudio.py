"""Tests for the fake LM Studio HTTP server and CLI stand-in."""

from __future__ import annotations

import asyncio
import json
import shlex
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from hypergravity_server.lmstudio import LMStudioClient, StreamEvent

SUPPORT_DIR = Path(__file__).resolve().parent / "support"
if str(SUPPORT_DIR) not in sys.path:
    sys.path.insert(0, str(SUPPORT_DIR))

from fake_lmstudio import FakeLMStudio


@pytest.fixture
def fake_lmstudio(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[FakeLMStudio, LMStudioClient, Path, Path]]:
    state_path = tmp_path / "state.json"
    fake_lms_script = SUPPORT_DIR / "fake_lms.py"
    lms_wrapper = tmp_path / "lms"
    lms_wrapper.write_text(
        "#!/bin/sh\n"
        f"exec {shlex.quote(sys.executable)} {shlex.quote(str(fake_lms_script))} \"$@\"\n",
        encoding="utf-8",
    )
    lms_wrapper.chmod(0o755)

    monkeypatch.setenv("HYPERGRAVITY_LMS_BIN", str(lms_wrapper))
    monkeypatch.setenv("FAKE_LMS_STATE", str(state_path))
    monkeypatch.setenv("FAKE_LMS_DELAY", "0")

    server = FakeLMStudio(state_path=state_path, port=0, delay=0.0)
    server.start()
    client = LMStudioClient(base_url=server.url)
    try:
        yield server, client, state_path, lms_wrapper
    finally:
        server.stop()


async def _collect_stream(
    client: LMStudioClient,
    messages: list[dict[str, Any]],
    model_id: str = "muse-glimmer-1.5-30b-mlx",
) -> list[StreamEvent]:
    events: list[StreamEvent] = []
    async for event in client.stream_chat_completion(
        model_id=model_id,
        messages=messages,
    ):
        events.append(event)
    return events


async def test_models_listed_with_sizes_and_loaded_state(
    fake_lmstudio: tuple[FakeLMStudio, LMStudioClient, Path, Path],
) -> None:
    server, client, state_path, _ = fake_lmstudio
    assert state_path.exists()
    assert await client.is_online() is True

    models = await client.list_models()
    by_id = {m.id: m for m in models}
    assert set(by_id.keys()) == {
        "muse-glimmer-1.5-30b-mlx",
        "coder-small-8b",
        "writer-14b",
    }

    glimmer = by_id["muse-glimmer-1.5-30b-mlx"]
    assert glimmer.loaded is True
    assert glimmer.size_bytes == 18_200_000_000
    assert glimmer.params_label == "30B"
    assert glimmer.quant_format == "MLX"
    assert glimmer.is_vision is True

    coder = by_id["coder-small-8b"]
    assert coder.loaded is False
    assert coder.size_bytes == 5_100_000_000
    assert coder.params_label == "8B"
    assert coder.quant_format == "GGUF"
    assert coder.is_vision is False

    writer = by_id["writer-14b"]
    assert writer.loaded is False
    assert writer.size_bytes == 8_400_000_000
    assert writer.params_label == "14B"
    assert writer.quant_format == "MLX"
    assert writer.is_vision is False

    instances = await client.get_loaded_instances()
    assert len(instances) == 1
    assert instances[0].model_id == "muse-glimmer-1.5-30b-mlx"
    assert instances[0].context_length == 32768

    async with httpx.AsyncClient() as http:
        v1_resp = await http.get(f"{server.url}/v1/models")
        v0_resp = await http.get(f"{server.url}/api/v0/models")
    assert v1_resp.status_code == 200
    assert len(v1_resp.json()["data"]) == 3
    assert v0_resp.status_code == 200
    v0_by_id = {item["id"]: item for item in v0_resp.json()["data"]}
    assert v0_by_id["muse-glimmer-1.5-30b-mlx"]["state"] == "loaded"
    assert v0_by_id["muse-glimmer-1.5-30b-mlx"]["loaded_context_length"] == 32768
    assert v0_by_id["coder-small-8b"]["state"] == "not-loaded"


async def test_load_model_with_new_context_length_and_missing_model_error(
    fake_lmstudio: tuple[FakeLMStudio, LMStudioClient, Path, Path],
) -> None:
    _, client, _, _ = fake_lmstudio
    updates: list[tuple[float, str]] = []

    async def on_progress(progress: float, detail: str) -> None:
        updates.append((progress, detail))

    await client.load_model_streaming(
        "coder-small-8b",
        context_length=65536,
        progress_cb=on_progress,
    )

    progresses = [p for p, _ in updates]
    assert any(0.1 < p < 0.9 for p in progresses)
    assert progresses[-1] == 1.0

    assert await client.is_model_loaded("coder-small-8b", context_length=65536) is True
    assert await client.get_loaded_models() == ["coder-small-8b"]

    with pytest.raises(RuntimeError, match="Failed to load model"):
        await client.load_model_streaming("does-not-exist", context_length=32768)


async def test_unload_all_single_unload_server_commands_and_empty_error(
    fake_lmstudio: tuple[FakeLMStudio, LMStudioClient, Path, Path],
) -> None:
    _, client, _, lms_wrapper = fake_lmstudio

    await client.unload_all()
    assert await client.get_loaded_models() == []

    with pytest.raises(RuntimeError, match="HTTP 400.*No models loaded"):
        await _collect_stream(client, [{"role": "user", "content": "hello"}])

    await client.load_model("writer-14b", context_length=16384)
    assert await client.get_loaded_models() == ["writer-14b"]

    unload_proc = subprocess.run(
        [str(lms_wrapper), "unload", "writer-14b"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert unload_proc.returncode == 0
    assert await client.get_loaded_models() == []

    start_proc = subprocess.run(
        [str(lms_wrapper), "server", "start"],
        capture_output=True,
        text=True,
        check=False,
    )
    status_proc = subprocess.run(
        [str(lms_wrapper), "server", "status"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert start_proc.returncode == 0
    assert status_proc.returncode == 0


async def test_stream_reasoning_and_text_say(
    fake_lmstudio: tuple[FakeLMStudio, LMStudioClient, Path, Path],
) -> None:
    server, client, _, _ = fake_lmstudio
    events = await _collect_stream(
        client,
        [{"role": "user", "content": "[say]"}],
    )

    reasoning_events = [e for e in events if e.kind == "reasoning_delta"]
    content_events = [e for e in events if e.kind == "content_delta"]
    done_events = [e for e in events if e.kind == "done"]

    assert len(reasoning_events) >= 2
    assert len(content_events) >= 4
    full_text = "".join(e.text for e in content_events)
    assert "\n\n" in full_text
    assert "- " in full_text
    assert "```python" in full_text
    assert len(done_events) == 1
    assert done_events[0].finish_reason == "stop"

    assert len(server.requests) == 1
    assert server.requests[0]["messages"][-1]["content"] == "[say]"


async def test_tool_call_reassembly_and_edit_scenario(
    fake_lmstudio: tuple[FakeLMStudio, LMStudioClient, Path, Path],
) -> None:
    server, client, _, _ = fake_lmstudio
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": "[edit src/report.py]"}
    ]

    # Confirm the raw SSE stream cuts tool call arguments into multiple pieces.
    async with httpx.AsyncClient() as http:
        raw_resp = await http.post(
            f"{server.url}/v1/chat/completions",
            json={
                "model": "muse-glimmer-1.5-30b-mlx",
                "messages": messages,
                "stream": True,
            },
        )
    assert raw_resp.status_code == 200
    tc_chunks = [
        line
        for line in raw_resp.text.splitlines()
        if line.startswith("data: ") and '"tool_calls"' in line and '"finish_reason": null' in line
    ]
    assert len(tc_chunks) >= 2

    # Step 1: update_plan with three steps, first in progress.
    ev0 = await _collect_stream(client, messages)
    tc0 = [e for e in ev0 if e.kind == "tool_calls"][0].tool_calls[0]
    assert tc0.name == "update_plan"
    plan_args = json.loads(tc0.arguments_json)
    assert len(plan_args["steps"]) == 3
    assert plan_args["steps"][0]["status"] == "in_progress"
    assert [e for e in ev0 if e.kind == "done"][0].finish_reason == "tool_calls"

    messages.append(
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": tc0.id,
                    "type": "function",
                    "function": {"name": tc0.name, "arguments": tc0.arguments_json},
                }
            ],
        }
    )
    messages.append(
        {
            "role": "tool",
            "tool_call_id": tc0.id,
            "content": "Updated plan with 3 step(s).",
        }
    )

    # Step 2: read_file target path.
    ev1 = await _collect_stream(client, messages)
    tc1 = [e for e in ev1 if e.kind == "tool_calls"][0].tool_calls[0]
    assert tc1.name == "read_file"
    assert json.loads(tc1.arguments_json) == {"path": "src/report.py"}
    assert tc1.id != tc0.id

    messages.append(
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": tc1.id,
                    "type": "function",
                    "function": {"name": tc1.name, "arguments": tc1.arguments_json},
                }
            ],
        }
    )
    messages.append(
        {
            "role": "tool",
            "tool_call_id": tc1.id,
            "content": (
                "File: src/report.py (lines 1-3 of 3)\n"
                "1: def parse(row):\n"
                '2:     day = row["date"]\n'
                "3:     return day"
            ),
        }
    )

    # Step 3: edit_file changes day = row["date"] to day = row.get("date").
    ev2 = await _collect_stream(client, messages)
    tc2 = [e for e in ev2 if e.kind == "tool_calls"][0].tool_calls[0]
    assert tc2.name == "edit_file"
    assert json.loads(tc2.arguments_json) == {
        "path": "src/report.py",
        "old_text": '    day = row["date"]',
        "new_text": '    day = row.get("date")',
    }
    assert tc2.id not in {tc0.id, tc1.id}

    assistant_edit = {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {
                "id": tc2.id,
                "type": "function",
                "function": {"name": tc2.name, "arguments": tc2.arguments_json},
            }
        ],
    }

    # Branch A: rejected edit leaves the file unchanged.
    rejected_messages = [
        *messages,
        assistant_edit,
        {
            "role": "tool",
            "tool_call_id": tc2.id,
            "content": "Rejected by user.",
        },
    ]
    ev_rej = await _collect_stream(client, rejected_messages)
    assert not [e for e in ev_rej if e.kind == "tool_calls"]
    rej_text = "".join(e.text for e in ev_rej if e.kind == "content_delta")
    assert "left as it was" in rej_text

    # Branch B: accepted edit updates plan to all done, then closes.
    accepted_messages = [
        *messages,
        assistant_edit,
        {
            "role": "tool",
            "tool_call_id": tc2.id,
            "content": "Successfully edited src/report.py",
        },
    ]
    ev3 = await _collect_stream(client, accepted_messages)
    tc3 = [e for e in ev3 if e.kind == "tool_calls"][0].tool_calls[0]
    assert tc3.name == "update_plan"
    final_steps = json.loads(tc3.arguments_json)["steps"]
    assert all(step["status"] == "done" for step in final_steps)

    accepted_messages.extend(
        [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": tc3.id,
                        "type": "function",
                        "function": {"name": tc3.name, "arguments": tc3.arguments_json},
                    }
                ],
            },
            {
                "role": "tool",
                "tool_call_id": tc3.id,
                "content": "Updated plan with 3 step(s).",
            },
        ]
    )
    ev4 = await _collect_stream(client, accepted_messages)
    closing = "".join(e.text for e in ev4 if e.kind == "content_delta")
    assert "src/report.py" in closing
    assert [e for e in ev4 if e.kind == "done"][0].finish_reason == "stop"


async def test_write_run_ask_long_fail_and_echo(
    fake_lmstudio: tuple[FakeLMStudio, LMStudioClient, Path, Path],
) -> None:
    _, client, _, _ = fake_lmstudio

    # [write PATH]
    w0 = await _collect_stream(client, [{"role": "user", "content": "[write notes.txt]"}])
    wtc = [e for e in w0 if e.kind == "tool_calls"][0].tool_calls[0]
    assert wtc.name == "write_file"
    assert json.loads(wtc.arguments_json)["path"] == "notes.txt"
    w1 = await _collect_stream(
        client,
        [
            {"role": "user", "content": "[write notes.txt]"},
            {"role": "tool", "tool_call_id": wtc.id, "content": "Created notes.txt (96 bytes)"},
        ],
    )
    assert "Wrote notes.txt" in "".join(e.text for e in w1 if e.kind == "content_delta")
    w_rej = await _collect_stream(
        client,
        [
            {"role": "user", "content": "[write notes.txt]"},
            {"role": "tool", "tool_call_id": wtc.id, "content": "Rejected by user."},
        ],
    )
    assert "not written" in "".join(e.text for e in w_rej if e.kind == "content_delta")

    # [run COMMAND]
    r0 = await _collect_stream(client, [{"role": "user", "content": "[run echo ok]"}])
    rtc = [e for e in r0 if e.kind == "tool_calls"][0].tool_calls[0]
    assert rtc.name == "run_command"
    assert json.loads(rtc.arguments_json)["command"] == "echo ok"
    r1 = await _collect_stream(
        client,
        [
            {"role": "user", "content": "[run echo ok]"},
            {"role": "tool", "tool_call_id": rtc.id, "content": "exit_code: 0\nstdout:\nok\n"},
        ],
    )
    assert "0" in "".join(e.text for e in r1 if e.kind == "content_delta")

    # [ask]
    a0 = await _collect_stream(client, [{"role": "user", "content": "[ask]"}])
    atc = [e for e in a0 if e.kind == "tool_calls"][0].tool_calls[0]
    assert atc.name == "ask_user"
    ask_args = json.loads(atc.arguments_json)
    assert len(ask_args["options"]) == 3
    a1 = await _collect_stream(
        client,
        [
            {"role": "user", "content": "[ask]"},
            {"role": "tool", "tool_call_id": atc.id, "content": "User answered: CSV"},
        ],
    )
    assert "CSV" in "".join(e.text for e in a1 if e.kind == "content_delta")

    # [long]
    long_events = await _collect_stream(client, [{"role": "user", "content": "[long]"}])
    long_pieces = [e.text for e in long_events if e.kind == "content_delta"]
    assert len(long_pieces) == 400
    assert long_pieces[0].startswith("1.")
    assert long_pieces[-1].startswith("400.")

    # [fail]
    with pytest.raises(RuntimeError, match="HTTP 500"):
        await _collect_stream(client, [{"role": "user", "content": "[fail]"}])

    # Default echo (first 80 characters)
    long_prompt = "x" * 100
    echo_events = await _collect_stream(client, [{"role": "user", "content": long_prompt}])
    echo_text = "".join(e.text for e in echo_events if e.kind == "content_delta")
    assert echo_text == f"You wrote: {'x' * 80}"


async def test_scripts_from_the_state_file(
    fake_lmstudio: tuple[FakeLMStudio, LMStudioClient, Path, Path],
) -> None:
    _, client, state_path, _ = fake_lmstudio
    state = json.loads(state_path.read_text())
    state["scripts"] = {
        "importer": [
            {"content": "I look first.", "tools": [{"name": "list_dir", "arguments": {"path": "."}}]},
            {"reasoning": "Nearly there.", "content": "Two words."},
        ]
    }
    state_path.write_text(json.dumps(state))
    messages: list[dict[str, Any]] = [{"role": "user", "content": "Test the importer"}]
    first = await _collect_stream(client, messages)
    assert [e.tool_calls[0].name for e in first if e.kind == "tool_calls"] == ["list_dir"]
    messages.append({"role": "tool", "tool_call_id": "x", "content": "a.py"})
    second = await _collect_stream(client, messages)
    assert "".join(e.text for e in second if e.kind == "content_delta") == "Two words."


async def test_loading_can_be_watched_and_stopped(
    fake_lmstudio: tuple[FakeLMStudio, LMStudioClient, Path, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, client, _, _ = fake_lmstudio
    monkeypatch.setenv("FAKE_LMS_DELAY", "5")
    assert client.loading is None
    assert client.cancel_load() is False
    load = asyncio.create_task(client.load_model("coder-small-8b", context_length=8192))
    for _ in range(200):
        await asyncio.sleep(0.02)
        if client.loading and client.loading["progress"] == 0.2:
            break
    assert client.loading == {
        "model_id": "coder-small-8b",
        "context_length": 8192,
        "progress": 0.2,
    }
    assert client.cancel_load() is True
    with pytest.raises(RuntimeError, match="stopped"):
        await load
    assert client.loading is None
    assert await client.get_loaded_models() == []
