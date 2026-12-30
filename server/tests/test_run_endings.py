"""Why a run ended, and what the Mac says about its models when the usual list is missing."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from hypergravity_server import agent as agent_module
from hypergravity_server import config, lmstudio, model_memory
from hypergravity_server.agent import (
    EMPTY_REPLY_NUDGE,
    MAX_EMPTY_REPLIES,
    AgentRunner,
    ApprovalManager,
    QuestionManager,
    SessionBroadcaster,
)
from hypergravity_server.db import Database, utc_now
from hypergravity_server.lmstudio import AccumulatedToolCall, LMStudioClient, StreamEvent
from hypergravity_server.models import ChatMessage

MODEL = "coder-30b"


def _says(text: str, finish_reason: str = "stop") -> list[StreamEvent]:
    events = [StreamEvent(kind="content_delta", text=text)] if text else []
    return [*events, StreamEvent(kind="done", finish_reason=finish_reason)]


def _looks(number: int) -> list[StreamEvent]:
    call = AccumulatedToolCall(id=f"call_{number}", name="list_dir", arguments_json="{}")
    return [
        StreamEvent(kind="tool_calls", tool_calls=[call]),
        StreamEvent(kind="done", finish_reason="tool_calls"),
    ]


def _reads(path: str, number: int) -> list[StreamEvent]:
    call = AccumulatedToolCall(id=f"read_{number}", name="read_file", arguments_json=json.dumps({"path": path}))
    return [StreamEvent(kind="tool_calls", tool_calls=[call]), StreamEvent(kind="done", finish_reason="tool_calls")]


class ScriptedModel(LMStudioClient):
    """Answers from a list. The last answer is given again when the list is used up."""

    def __init__(self, turns: list[list[StreamEvent]], gate: asyncio.Event | None = None) -> None:
        super().__init__(base_url="http://127.0.0.1:1234")
        self.turns = turns
        self.gate = gate
        self.requests: list[list[dict[str, Any]]] = []

    async def is_online(self) -> bool:
        return True

    async def get_loaded_models(self) -> list[str]:
        return [MODEL]

    async def list_models(self) -> list[Any]:
        return []

    async def stream_chat_completion(
        self, *, messages: list[dict[str, Any]], **_: Any
    ) -> AsyncIterator[StreamEvent]:
        self.requests.append(messages)
        for event in self.turns.pop(0) if len(self.turns) > 1 else self.turns[0]:
            yield event
            if self.gate is not None and event.kind == "content_delta":
                await self.gate.wait()


class Listener:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.events.append(payload)

    def last_idle(self) -> dict[str, Any] | None:
        idle = [e for e in self.events if e.get("type") == "status" and e.get("state") == "idle"]
        return idle[-1] if idle else None


async def _start(
    tmp_path: Path, model: ScriptedModel
) -> tuple[Database, AgentRunner, Listener, str]:
    db = Database(tmp_path / "runs.db")
    await db.init()
    session = await db.create_session(
        title="Runs", workspace_path=str(tmp_path), model_id=MODEL
    )
    broadcaster = SessionBroadcaster()
    listener = Listener()
    broadcaster.connect(session.id, listener)
    runner = AgentRunner(
        db=db,
        lmstudio=model,
        broadcaster=broadcaster,
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    await runner.handle_user_message(session.id, "Go")
    return db, runner, listener, session.id


async def _until(condition: Any) -> None:
    for _ in range(500):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("it did not happen within five seconds")


async def _run(tmp_path: Path, model: ScriptedModel) -> tuple[dict[str, Any], dict[str, Any]]:
    """Runs to the end. Returns the last status and what the session's list entry says."""
    db, _, listener, session_id = await _start(tmp_path, model)
    await _until(lambda: listener.last_idle() is not None)
    stored = await db.get_session(session_id)
    assert stored is not None and stored.last_run is not None
    status = listener.last_idle()
    assert status is not None
    assert status["last_run"] == stored.last_run.model_dump()
    return status, stored.last_run.model_dump()



async def test_a_finished_run_says_so_with_its_times(tmp_path: Path) -> None:
    _, run = await _run(tmp_path, ScriptedModel([_says("All done.")]))
    assert run["outcome"] == "completed"
    assert run["detail"] is None
    assert run["started_at"] <= run["ended_at"]



async def test_an_answer_that_got_too_long_is_cut_off(tmp_path: Path) -> None:
    _, run = await _run(tmp_path, ScriptedModel([_says("It goes on and", "length")]))
    assert run["outcome"] == "cut_off"



async def test_an_empty_reply_is_asked_to_go_on_and_can_still_finish(tmp_path: Path) -> None:
    model = ScriptedModel([_says(""), _says("Now it is done.")])
    db, _, listener, session_id = await _start(tmp_path, model)
    await _until(lambda: listener.last_idle() is not None)
    stored = await db.get_session(session_id)
    assert stored is not None and stored.last_run is not None
    assert stored.last_run.outcome == "completed"
    assert model.requests[1][-1] == {"role": "user", "content": EMPTY_REPLY_NUDGE}
    # The model alone sees the reminder, the conversation does not keep it.
    assert all(EMPTY_REPLY_NUDGE not in m.content for m in await db.list_messages(session_id))



async def test_a_model_that_stays_silent_is_not_called_done(tmp_path: Path) -> None:
    model = ScriptedModel([_says("  \n")])
    _, run = await _run(tmp_path, model)
    assert run["outcome"] == "empty"
    assert len(model.requests) == 1 + MAX_EMPTY_REPLIES



async def test_a_tool_in_between_starts_the_count_anew(tmp_path: Path) -> None:
    turns = [_says(""), _says(""), _looks(1), _says(""), _says(""), _says("Done.")]
    model = ScriptedModel(turns)
    _, run = await _run(tmp_path, model)
    assert run["outcome"] == "completed"
    assert len(model.requests) == 6



async def test_long_work_has_no_limit_of_steps_and_takes_a_message_on_the_way(
    tmp_path: Path,
) -> None:
    runners: list[tuple[AgentRunner, str]] = []

    class Long(ScriptedModel):
        async def stream_chat_completion(self, *, messages: list[dict[str, Any]], **given: Any) -> AsyncIterator[StreamEvent]:
            if len(self.requests) == 200:
                runner, session_id = runners[0]
                await runner.handle_steer(session_id, "And the second half too", mode="queue")
            async for event in super().stream_chat_completion(messages=messages, **given):
                yield event

    for number in range(300):
        (tmp_path / f"part{number}.txt").write_text(f"part {number}\n")
    turns = [_reads(f"part{number}.txt", number) for number in range(300)] + [_says("Done.")]
    model = Long(turns)
    db, runner, listener, session_id = await _start(tmp_path, model)
    runners.append((runner, session_id))
    for _ in range(12):
        if listener.last_idle() is None:
            await asyncio.wait([runner._rt(session_id).active_task or asyncio.sleep(0)], timeout=10)
            await asyncio.sleep(0.1)
    status = listener.last_idle()
    assert status["last_run"]["outcome"] == "completed", status
    assert len(model.requests) == 301
    assert any("And the second half too" in str(m.get("content")) for m in model.requests[201])
    assert not [e for e in listener.events if e.get("type") in ("error", "steer_cancelled")]


async def test_a_failure_keeps_its_reason(tmp_path: Path) -> None:
    class Failing(ScriptedModel):
        async def stream_chat_completion(self, **_: Any) -> AsyncIterator[StreamEvent]:
            yield StreamEvent(kind="content_delta", text="Half")
            raise RuntimeError("The model crashed")

    _, run = await _run(tmp_path, Failing([]))
    assert (run["outcome"], run["detail"]) == (
        "error",
        "LM Studio couldn’t finish replying. It said: The model crashed.",
    )



@pytest.mark.parametrize(("by_hand", "outcome"), [(True, "stopped"), (False, "interrupted")])
async def test_stopping_by_hand_is_not_the_helper_going_away(
    tmp_path: Path, by_hand: bool, outcome: str
) -> None:
    model = ScriptedModel([_says("Half")], gate=asyncio.Event())
    db, runner, listener, session_id = await _start(tmp_path, model)
    await _until(lambda: any(e.get("type") == "content_delta" for e in listener.events))
    working = await db.get_session(session_id)
    assert working is not None and working.last_run is None
    if by_hand:
        await runner.stop(session_id)
        # A second one changes nothing about how it ended.
        await runner.stop(session_id, outcome="interrupted")
    else:
        await runner.shutdown()
    stored = await db.get_session(session_id)
    assert stored is not None and stored.last_run is not None
    assert stored.last_run.outcome == outcome



async def test_a_helper_that_was_killed_leaves_a_trace(tmp_path: Path) -> None:
    db = Database(tmp_path / "killed.db")
    await db.init()
    killed = await db.create_session(title="A", workspace_path=str(tmp_path), model_id=MODEL)
    done = await db.create_session(title="B", workspace_path=str(tmp_path), model_id=MODEL)
    new = await db.create_session(title="C", workspace_path=str(tmp_path), model_id=MODEL)
    await db.begin_run(killed.id, utc_now())
    await db.begin_run(done.id, utc_now())
    await db.end_run(done.id, "completed")

    after = Database(tmp_path / "killed.db")
    await after.init()
    runner = AgentRunner(
        db=after,
        lmstudio=ScriptedModel([]),
        broadcaster=SessionBroadcaster(),
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    await runner.reconcile_startup()
    runs = {s.id: s.last_run for s in await after.list_sessions()}
    assert runs[killed.id] is not None and runs[killed.id].outcome == "interrupted"
    assert runs[done.id] is not None and runs[done.id].outcome == "completed"
    assert runs[new.id] is None



async def test_a_database_from_before_gets_the_new_columns(tmp_path: Path) -> None:
    path = tmp_path / "older.db"
    db = Database(path)
    await db.init()
    session = await db.create_session(title="Old", workspace_path=str(tmp_path), model_id=MODEL)
    with sqlite3.connect(path) as conn:
        for column in ("run_outcome", "run_detail", "run_started_at", "run_ended_at"):
            conn.execute(f"ALTER TABLE sessions DROP COLUMN {column}")
    again = Database(path)
    await again.init()
    stored = await again.get_session(session.id)
    assert stored is not None and stored.last_run is None
    await again.begin_run(session.id, utc_now())
    assert await again.end_run(session.id, "completed") is not None


# ---------------------------------------------------------------------------
# How much memory the model really takes
# ---------------------------------------------------------------------------


def test_amounts_are_read_as_top_writes_them() -> None:
    assert model_memory.parse_amount("19G") == 19 * 1024**3
    assert model_memory.parse_amount("512M+") == 512 * 1024**2
    assert model_memory.parse_amount("0B") == 0
    assert model_memory.parse_amount("N/A") is None


def test_only_the_programs_that_run_models_are_counted() -> None:
    listing = "\n".join(
        [
            "  101 /Users/someone/.lmstudio/extensions/backends/vendor/node /x/llmworker.js",
            "  102 /Users/someone/.lmstudio/bin/lms ps --json",
            "  103 /usr/bin/tail -f /Users/someone/.lmstudio/server-logs/today.log",
            "  104 /Applications/LM Studio.app/Contents/MacOS/LM Studio",
            "not a line",
        ]
    )
    assert model_memory.parse_engine_pids(listing) == [101]


def test_the_compressed_part_is_read_with_the_size() -> None:
    top = "\n".join(
        [
            "Processes: 700 total",
            "PID    MEM   CMPRS",
            "101    19G   17G",
            "102    40M   0B",
            "999    5G    1G",
        ]
    )
    assert model_memory.parse_top(top, [101, 102]) == (19 * 1024**3, 17 * 1024**3)
    # Small programs only: nothing is known about a model then.
    assert model_memory.parse_top(top, [102]) is None


def _vm_stat(stored: int) -> str:
    return (
        "Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
        "Pages free:                               72632.\n"
        f"Pages stored in compressor:             {stored}.\n"
        "Pages occupied by compressor:           1134644.\n"
    )


def test_a_compressed_model_is_in_memory() -> None:
    gib = 1024**3
    # Measured on 25 December: 17 GB of the model were compressed, all compressed memory held
    # 21.4 GB, and waking the model up read less than 2 GB from the disk.
    assert model_memory.certainly_on_disk(17 * gib, _vm_stat(1_304_932)) == 0
    # All compressed memory holds 5 GB, so 12 of the 17 can only be on the disk.
    assert model_memory.certainly_on_disk(17 * gib, _vm_stat(5 * gib // 16384)) == 12 * gib
    # Where nobody can tell, nothing is claimed.
    assert model_memory.certainly_on_disk(17 * gib, "") == 0


def test_the_measurement_puts_the_figures_together(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = {
        "/bin/ps": "101 /Users/someone/.lmstudio/extensions/backends/vendor/node /x/llmworker.js",
        "/usr/bin/top": "PID    MEM   CMPRS\n101    18G   17G",
        "/usr/bin/vm_stat": _vm_stat(1_304_932),
    }
    monkeypatch.setattr(model_memory.sys, "platform", "darwin")
    monkeypatch.setattr(model_memory, "_run_short_cmd", lambda args, timeout=1.5: answers[args[0]])
    assert model_memory.measure() == (18 * 1024**3, 0)


def test_memory_is_short_only_when_macos_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    def telemetry(level: str) -> float:
        def answer(args: list[str], timeout: float = 1.5) -> str | None:
            if args[-1] == "kern.memorystatus_vm_pressure_level":
                return level
            if args[-1] == "vm.swapusage":
                return "total = 11264.00M  used = 10240.00M  free = 1024.00M  (encrypted)"
            return None

        monkeypatch.setattr(config.platform, "IS_WINDOWS", False)
        monkeypatch.setattr(config.sys, "platform", "darwin")
        monkeypatch.setattr(config.shutil, "which", lambda name: name)
        monkeypatch.setattr(config, "_run_short_cmd", answer)
        return config.get_memory_telemetry()["swap_used_gb"]

    # What went to the disk hours ago is no sign that memory is short now.
    assert telemetry("1") == 0.0
    assert telemetry("2") == 10.0
    assert telemetry("4") == 10.0



async def test_the_memory_is_measured_once_until_a_model_comes_or_goes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    def measure() -> tuple[int, int]:
        nonlocal calls
        calls += 1
        return 20 * 1024**3, 5 * 1024**3

    monkeypatch.setattr(model_memory, "measure", measure)
    memory = model_memory.ModelMemory()
    here = "http://127.0.0.1:1234/v1"
    first = await memory.read(here)
    assert first == {"model_memory_gb": 20.0, "model_moved_out_gb": 5.0}
    assert await memory.read(here) == first
    assert calls == 1
    memory.forget()
    await memory.read(here)
    assert calls == 2
    # LM Studio on another Mac: this one's memory says nothing about it.
    assert await memory.read("http://studio.local:1234/v1") == {
        "model_memory_gb": None,
        "model_moved_out_gb": None,
    }
    await memory.close()


# ---------------------------------------------------------------------------
# Models, when the command line tool does not answer
# ---------------------------------------------------------------------------


def _serve(monkeypatch: pytest.MonkeyPatch, answers: dict[str, Any]) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        answer = answers.get(request.url.path)
        return httpx.Response(404) if answer is None else httpx.Response(200, json=answer)

    real = httpx.AsyncClient

    def client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        return real(*args, **{**kwargs, "transport": httpx.MockTransport(handle)})

    monkeypatch.setattr(lmstudio.httpx, "AsyncClient", client)



async def test_sizes_and_names_stay_known_when_the_tool_is_silent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def silent(*_: Any, **__: Any) -> tuple[int, str, str]:
        raise TimeoutError

    client = LMStudioClient(base_url="http://127.0.0.1:1234")
    monkeypatch.setattr(client, "_run_lms", silent)
    answers: dict[str, Any] = {
        "/api/v1/models": {
            "models": [
                {
                    "type": "llm",
                    "key": MODEL,
                    "display_name": "Coder 30B",
                    "size_bytes": 17_404_952_403,
                    "loaded_instances": [{"id": MODEL, "config": {"context_length": 131072}}],
                },
                {"type": "embedding", "key": "words-small", "size_bytes": 80_000_000},
            ]
        },
        "/api/v0/models": {"data": [{"id": MODEL, "type": "llm", "state": "loaded"}]},
    }
    _serve(monkeypatch, answers)
    first = await client.list_models()
    assert [(m.id, m.display_name, m.size_bytes, m.loaded) for m in first] == [
        (MODEL, "Coder 30B", 17_404_952_403, True)
    ]
    assert [i.context_length for i in await client.get_loaded_instances()] == [131072]

    # Only the oldest list is left, which has neither names nor sizes.
    del answers["/api/v1/models"]
    second = await client.list_models()
    assert [(m.id, m.display_name, m.size_bytes, m.loaded) for m in second] == [
        (MODEL, "Coder 30B", 17_404_952_403, True)
    ]


async def test_an_error_without_words_still_says_what_happened(tmp_path: Path) -> None:
    class Silent(ScriptedModel):
        async def stream_chat_completion(self, **_: Any) -> AsyncIterator[StreamEvent]:
            raise httpx.ReadTimeout("")
            yield  # pragma: no cover

    db, _, listener, session_id = await _start(tmp_path, Silent([]))
    await _until(lambda: listener.last_idle() is not None)
    stored = await db.get_session(session_id)
    assert stored is not None and stored.last_run is not None
    assert stored.last_run.outcome == "error"
    assert stored.last_run.detail == "LM Studio timed out. Try again."
    errors = [e["message"] for e in listener.events if e["type"] == "error"]
    assert errors == ["LM Studio timed out. Try again."]


class SlowStudio:
    """Takes its time before the first word, like a model that reads a long conversation."""

    def __init__(self, first_word_after: float, *, stays: bool = True) -> None:
        self.first_word_after = first_word_after
        self.stays = stays
        self.asked = 0

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        async def answer(status: int, *parts: bytes) -> None:
            await send({"type": "http.response.start", "status": status, "headers": []})
            for part in parts:
                await send({"type": "http.response.body", "body": part, "more_body": True})
            await send({"type": "http.response.body", "body": b""})

        if scope["path"] == "/v1/models":
            self.asked += 1
            await answer(200 if self.stays else 503, b"{}")
            return
        await asyncio.sleep(self.first_word_after)
        await answer(
            200,
            b'data: {"choices":[{"delta":{"content":"Hello"}}]}\n\n',
            b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n',
            b"data: [DONE]\n\n",
        )


def _client_for(studio: SlowStudio, monkeypatch: pytest.MonkeyPatch) -> LMStudioClient:
    real = httpx.AsyncClient

    def connected(**options: Any) -> httpx.AsyncClient:
        return real(transport=httpx.ASGITransport(app=studio), **options)

    monkeypatch.setattr(lmstudio.httpx, "AsyncClient", connected)
    client = LMStudioClient(base_url="http://127.0.0.1:1234")
    client.check_every = 0.05
    return client


async def test_it_waits_as_long_as_the_model_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    studio = SlowStudio(0.4)
    client = _client_for(studio, monkeypatch)
    events = [e async for e in client.stream_chat_completion(model_id=MODEL, messages=[])]
    assert "".join(e.text for e in events if e.kind == "content_delta") == "Hello"
    # It made sure meanwhile that LM Studio was still there.
    assert studio.asked >= 3


async def test_it_does_not_wait_for_a_studio_that_is_gone(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client_for(SlowStudio(30, stays=False), monkeypatch)
    with pytest.raises(RuntimeError, match="LM Studio stopped responding"):
        async with asyncio.timeout(5):
            _ = [e async for e in client.stream_chat_completion(model_id=MODEL, messages=[])]


async def test_a_long_conversation_keeps_its_beginning_for_many_steps(tmp_path: Path) -> None:
    db, runner, _, session_id = await _start(tmp_path, ScriptedModel([_says("Done.")]))
    session = await db.get_session(session_id)
    assert session is not None
    session.context_length = 16384
    history = [
        ChatMessage(
            id=f"m{n}", session_id=session_id, role="user", content=f"{n} " + "word " * 300,
            created_at=utc_now(),
        )
        for n in range(120)
    ]
    beginnings = []
    for count in range(60, 120):
        messages = runner._build_openai_messages(session, history[:count])
        assert messages[-1]["content"] == history[count - 1].content
        assert runner._estimate_group_tokens(messages) <= 16384
        beginnings.append(messages[1]["content"][:4])
    # A new beginning means that the model reads everything anew.
    assert len(set(beginnings)) <= 6


@pytest.mark.parametrize(
    ("tool", "arguments", "words"),
    [
        ("write_file", '{"path": "src/main.py", "content": "a\\nb\\nc', "Writing main.py, 2 lines"),
        ("write_file", '{"pa', "Writing a change"),
        ("run_command", '{"command": "ls', "Writing a command"),
        ("read_file", '{"path": "a.py"', "Choosing the next step"),
    ],
)
def test_a_tool_call_that_is_being_written_has_words(tool: str, arguments: str, words: str) -> None:
    assert agent_module.draft_words(tool, arguments) == words


def test_a_tool_call_that_is_held_back_says_so() -> None:
    assert agent_module.draft_words("write_file", "", 9) == "Writing a change"
    assert (
        agent_module.draft_words("write_file", "", 10)
        == "Writing a file, LM Studio sends it when done"
    )
    assert (
        agent_module.draft_words("update_plan", "", 60)
        == "Writing the next step, LM Studio sends it when done"
    )
    # Where the text arrives while it is written, its name and its lines say more.
    assert agent_module.draft_words("write_file", '{"path": "a.py"', 60) == "Writing a.py"


class HeldBack(ScriptedModel):
    """Names two tool calls right after each other and then says nothing for a while."""

    async def stream_chat_completion(
        self, *, messages: list[dict[str, Any]], **_: Any
    ) -> AsyncIterator[StreamEvent]:
        self.requests.append(messages)
        if len(self.requests) == 1:
            yield StreamEvent(kind="tool_draft", tool_name="update_plan", text="")
            yield StreamEvent(kind="tool_draft", tool_name="write_file", text="")
            await asyncio.sleep(0.3)
            for event in _looks(1):
                yield event
        else:
            for event in _says("Done."):
                yield event


async def test_the_words_for_a_held_back_file_are_sent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(agent_module, "DRAFT_CHECK_EVERY", 0.01)
    monkeypatch.setattr(agent_module, "DRAFT_SILENT_AFTER", 0.1)
    _, runner, listener, session_id = await _start(tmp_path, HeldBack([]))
    await _until(lambda: listener.last_idle() is not None)
    told = [
        e["detail"] for e in listener.events
        if e.get("type") == "status" and e.get("state") == "streaming"
    ]
    # The second name came right after the first one, and it is the one that counts.
    assert told[:2] == ["Writing a change", "Writing a file, LM Studio sends it when done"]
    assert told.count("Writing a file, LM Studio sends it when done") == 1
    assert runner.get_runtime_status(session_id)[0] is False
