"""Targeted regression tests for Workstream C server, localmodels, agents, terminal, and perf fixes."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import AsyncIterator
from contextlib import suppress
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import WebSocket
from support.programs import SHELL

from hypergravity_server import i18n, mcp_client, terminal
from hypergravity_server.agent import (
    AgentRunner,
    ApprovalManager,
    QuestionManager,
    SessionBroadcaster,
)
from hypergravity_server.agents import acp, bridge, claude_code, early, process as agent_process
from hypergravity_server.agents.turn import AgentTurn
from hypergravity_server.config import ServerConfig
from hypergravity_server.db import Database, utc_now
from hypergravity_server.files.net import Nets
from hypergravity_server.lifecycle import CommandRegistry
from hypergravity_server.lmstudio import LMStudioClient, StreamEvent
from hypergravity_server.localmodels import fit, getting, llama, mlx, process as lm_process, service as lm_service
from hypergravity_server.localmodels.find import Found
from hypergravity_server.localmodels.library import Engines, Entry, Library
from hypergravity_server.main import EventHub, create_app
from hypergravity_server.models import ChatMessage, ModelReadyRequest, SessionSummary
from hypergravity_server.work_steps import WorkSteps


# ---------------------------------------------------------------------------
# SessionBroadcaster: send_to scrubbing, serialization, and 1013 backpressure
# ---------------------------------------------------------------------------


async def test_broadcaster_send_to_scrubs_and_closes_on_full_queue(tmp_path: Path) -> None:
    secret = "sk-" + "supersecret-send-to-987654321"
    (tmp_path / ".env").write_text(f"API_KEY={secret}\n")

    nets = Nets()
    await nets.begin("s1", str(tmp_path))

    hub = SessionBroadcaster()
    hub.nets = nets

    sent: list[dict[str, Any]] = []
    closed_codes: list[int] = []

    class FakeWs:
        async def send_json(self, payload: dict[str, Any]) -> None:
            sent.append(payload)

        async def close(self, code: int = 1000) -> None:
            closed_codes.append(code)

    ws = FakeWs()
    hub.connect("s1", ws)  # type: ignore[arg-type]
    try:
        await hub.send_to("s1", ws, {"type": "error", "message": f"bad {secret}"})  # type: ignore[arg-type]
        await asyncio.sleep(0.02)
        assert len(sent) == 1
        assert secret not in sent[0]["message"]

        # Fill the target subscriber queue and verify send_to disconnects and closes with 1013.
        sub = hub._subscribers["s1"][ws]  # type: ignore[index]
        sub._task.cancel()
        with suppress(asyncio.CancelledError):
            await sub._task
        while not sub.queue.full():
            sub.queue.put_nowait({"type": "pad"})
        await hub.send_to("s1", ws, {"type": "error", "message": "overflow"})  # type: ignore[arg-type]
        assert closed_codes == [1013]
        assert not hub.has_listeners("s1")
    finally:
        hub.close_all()


async def test_broadcaster_preserializes_once_per_locale_for_starlette_websockets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class StarletteWs(WebSocket):
        def __init__(self) -> None:
            self.texts: list[str] = []
            self.jsons: list[dict[str, Any]] = []

        async def send_text(self, data: str) -> None:
            self.texts.append(data)

        async def send_json(self, data: Any, mode: str = "text") -> None:
            self.jsons.append(data)

        async def close(self, code: int = 1000, reason: str | None = None) -> None:
            pass

    hub = SessionBroadcaster()
    ws1, ws2, ws_de = StarletteWs(), StarletteWs(), StarletteWs()
    mock_ws = AsyncMock()
    hub.connect("s1", ws1)
    hub.connect("s1", ws2)
    hub.connect("s1", ws_de)
    hub.set_locale("s1", ws_de, "de")
    hub.connect("s1", mock_ws)

    dumps_calls = 0
    real_dumps = json.dumps

    def counted_dumps(*args: Any, **kwargs: Any) -> str:
        nonlocal dumps_calls
        dumps_calls += 1
        return real_dumps(*args, **kwargs)

    monkeypatch.setattr("hypergravity_server.agent.json.dumps", counted_dumps)
    try:
        canonical = {"type": "work_updated", "work": {"line": "Done"}}
        await hub.broadcast_work("s1", canonical, lambda: {"line": f"loc-{i18n.CURRENT_LOCALE.get()}"})
        await asyncio.sleep(0.03)
        # Serialized once for default ("en", shared by ws1 and ws2) and once for "de" (ws_de).
        assert dumps_calls == 2
        assert ws1.texts == ws2.texts == [real_dumps(canonical, separators=(",", ":"), ensure_ascii=False)]
        assert json.loads(ws_de.texts[0]) == {"type": "work_updated", "work": {"line": "loc-de"}}
        assert not ws1.jsons and not ws2.jsons and not ws_de.jsons
        mock_ws.send_json.assert_awaited_once_with(canonical)
    finally:
        hub.close_all()


# ---------------------------------------------------------------------------
# EventHub._notify close task tracking & lifespan sweep cleanup
# ---------------------------------------------------------------------------


async def test_event_hub_notify_tracks_and_suppresses_close_errors() -> None:
    hub = EventHub()
    ws = AsyncMock()
    ws.close = AsyncMock(side_effect=RuntimeError("socket already closed"))
    hub.connect(ws)
    sub = hub._subscribers[ws]
    sub.watches_sessions = True
    sub._task.cancel()
    with suppress(asyncio.CancelledError):
        await sub._task
    while not sub.queue.full():
        sub.queue.put_nowait({"type": "pad"})

    hub._notify()
    assert len(hub._closing) <= 1
    await asyncio.sleep(0.02)
    ws.close.assert_awaited_once_with(code=1013)
    assert not hub._closing
    hub.close_all()


async def test_app_lifespan_cancels_and_awaits_sweep_and_closes_proxy_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = threading.Event()
    release = threading.Event()

    def slow_sweep(_parent: Path) -> None:
        started.set()
        release.wait(timeout=2.0)

    monkeypatch.setattr("hypergravity_server.main.drop_old_kept_before", slow_sweep)
    cfg = ServerConfig(token="tok", default_workspace=str(tmp_path))
    app = create_app(
        config=cfg,
        db=Database(tmp_path / "sweep.db"),
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        enable_mdns=False,
        enable_wormhole=False,
    )
    async with app.router.lifespan_context(app):
        proxy_client = app.state.preview_proxy_client
        assert not proxy_client.is_closed
        await asyncio.to_thread(started.wait, 2.0)
        release.set()
    assert proxy_client.is_closed


# ---------------------------------------------------------------------------
# LocalModels fixes (getting, service, llama, mlx, process)
# ---------------------------------------------------------------------------


async def test_getting_search_and_suggested_call_room_usual_off_event_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    main_tid = threading.get_ident()
    threads: list[int] = []

    def fake_room() -> fit.Room:
        threads.append(threading.get_ident())
        return fit.Room(limit=24 * 10**9, free=24 * 10**9)

    monkeypatch.setattr(fit, "room_usual", fake_room)

    lib = Library(tmp_path / "settings", home=tmp_path, env={}, use_spotlight=False)
    g = getting.Getting(lib, Engines(), AsyncMock())
    g.hub.search = AsyncMock(return_value=[])
    try:
        res_search = await g.search("qwen")
        res_suggested = await g.suggested()
        assert res_search["models"] == []
        assert "models" in res_suggested
        assert len(threads) == 2
        assert all(tid != main_tid for tid in threads)
    finally:
        await g.close()


async def test_local_service_read_in_advance_does_not_clobber_replaced_loaded(tmp_path: Path) -> None:
    lib = Library(tmp_path / "settings", home=tmp_path, env={}, use_spotlight=False)
    svc = lm_service.LocalModels(lib, lm_service.Installed(), base_url="http://127.0.0.1:9")
    stop_started = asyncio.Event()
    allow_stop = asyncio.Event()

    class DeadEngine:
        alive = False

        async def stop(self) -> None:
            stop_started.set()
            await allow_stop.wait()

    entry_old = Entry(id="old", found=Found(str(tmp_path / "old.gguf"), "gguf"), title="Old")
    entry_new = Entry(id="new", found=Found(str(tmp_path / "new.gguf"), "gguf"), title="New")
    loaded_old = lm_service.Loaded(entry=entry_old, engine=DeadEngine(), wished=4096)  # type: ignore[arg-type]
    loaded_new = lm_service.Loaded(entry=entry_new, engine=DeadEngine(), wished=4096)  # type: ignore[arg-type]
    svc._loaded = loaded_old

    async def empty_gen() -> AsyncIterator[StreamEvent]:
        if False:
            yield StreamEvent(kind="done")

    svc._read_in_advance(loaded_old, "conv1", empty_gen)  # type: ignore[arg-type]
    await asyncio.wait_for(stop_started.wait(), timeout=2.0)
    # Replace self._loaded while old engine is stopping.
    svc._loaded = loaded_new
    allow_stop.set()
    assert svc._reading_ahead is not None
    await svc._reading_ahead
    assert svc._loaded is loaded_new


async def test_llama_came_up_awaits_cancelled_watching_before_look(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    order: list[str] = []
    watch_entered = asyncio.Event()
    call_num = 0

    class FakeChild:
        own = tmp_path

        async def start(self) -> None:
            pass

        async def lines(self) -> AsyncIterator[str]:
            await watch_entered.wait()
            yield f'{llama._STATE}{{"state":"ready"}}'

        async def wait(self) -> int:
            return 0

    engine = llama.LlamaEngine(
        tmp_path / "llama-server",
        Found(str(tmp_path / "m.gguf"), "gguf", size=1000),
        4096,
        base=tmp_path,
    )
    engine.child = FakeChild()  # type: ignore[assignment]
    engine._open = MagicMock(return_value=MagicMock())  # type: ignore[method-assign]
    engine._read_template = AsyncMock(return_value="")  # type: ignore[method-assign]

    def fake_look() -> None:
        nonlocal call_num
        call_num += 1
        order.append(f"look-{call_num}")

    engine.look = fake_look  # type: ignore[method-assign]
    engine.memory_bytes = lambda: 0  # type: ignore[method-assign]

    orig_sleep = asyncio.sleep

    async def tracked_sleep(delay: float) -> None:
        watch_entered.set()
        try:
            await orig_sleep(delay)
        except asyncio.CancelledError:
            order.append("watch-cancelled")
            raise

    monkeypatch.setattr(llama.asyncio, "sleep", tracked_sleep)
    assert await engine._came_up(AsyncMock()) is True
    assert order == ["look-1", "watch-cancelled", "look-2"]


async def test_mlx_hint_suppresses_engine_error_stop_gathers_and_throttles_tool_drafts(
    tmp_path: Path,
) -> None:
    engine = mlx.MlxEngine(tmp_path, Found(str(tmp_path), "mlx"), 4096, base=tmp_path)
    engine._send = AsyncMock(side_effect=lm_process.EngineError("gone"))  # type: ignore[method-assign]
    engine.hint("c1", "a.py", "text")
    await asyncio.sleep(0.02)
    assert not engine._hints

    # stop() cancels and gathers both _hints and _listening.
    hint_cancelled = False
    listen_cancelled = False

    async def slow_hint() -> None:
        nonlocal hint_cancelled
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            hint_cancelled = True
            raise

    async def slow_listen() -> None:
        nonlocal listen_cancelled
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            listen_cancelled = True
            raise

    engine.child = None
    engine._hints.add(asyncio.create_task(slow_hint()))
    engine._listening = asyncio.create_task(slow_listen())
    await asyncio.sleep(0)
    await engine.stop()
    assert hint_cancelled and listen_cancelled
    assert not engine._hints and engine._listening is None

    # Throttled tool_draft emissions on large tool arguments.
    payload = '{"path":"big.txt","content":"' + ("a" * 8192) + '"}'

    async def fake_events() -> AsyncIterator[dict[str, Any]]:
        yield {"event": "call", "name": "write_file"}
        for i in range(0, len(payload), 8):
            yield {"event": "arguments", "index": 0, "text": payload[i : i + 8]}
        yield {
            "event": "end",
            "why": "stop",
            "kept": 0,
            "read": 10,
            "read_seconds": 0.1,
            "written": 100,
            "write_seconds": 0.1,
            "guessed": 0,
        }

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def fake_order(*args: Any, **kwargs: Any) -> AsyncIterator[AsyncIterator[dict[str, Any]]]:
        yield fake_events()

    engine._order = fake_order  # type: ignore[method-assign]
    events = [
        ev
        async for ev in engine.answer([{"role": "user", "content": "write"}], None, 0.0, "c1")
    ]
    drafts = [ev for ev in events if ev.kind == "tool_draft"]
    # Over 1000 8-byte chunks arrived, but emissions were throttled to well under 100.
    assert len(drafts) < 80
    assert drafts[-1].text == payload
    tool_calls_ev = next(ev for ev in events if ev.kind == "tool_calls")
    assert tool_calls_ev.tool_calls[0].arguments_json == payload


async def test_localmodels_process_caches_libc_and_offloads_rmtree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert lm_process._LIBC is not None or sys.platform == "win32"
    cdll_calls = 0

    def fail_cdll(*args: Any, **kwargs: Any) -> Any:
        nonlocal cdll_calls
        cdll_calls += 1
        raise AssertionError("ctypes.CDLL should not be called per invocation")

    monkeypatch.setattr(lm_process.ctypes, "CDLL", fail_cdll)
    assert lm_process.own_memory(os.getpid()) >= 0
    assert cdll_calls == 0

    main_tid = threading.get_ident()
    rmtree_threads: list[int] = []
    real_rmtree = lm_process.shutil.rmtree

    def spy_rmtree(*args: Any, **kwargs: Any) -> Any:
        rmtree_threads.append(threading.get_ident())
        return real_rmtree(*args, **kwargs)

    monkeypatch.setattr(lm_process.shutil, "rmtree", spy_rmtree)
    child = lm_process.Child(Path("/bin/true"), lambda own: [], base=tmp_path)
    child.own.mkdir(parents=True, exist_ok=True)
    await child.end()
    assert rmtree_threads == [tid for tid in rmtree_threads if tid != main_tid]
    assert len(rmtree_threads) == 1
    assert not child.own.exists()


# ---------------------------------------------------------------------------
# Claude Code stale agent_mode on denial
# ---------------------------------------------------------------------------


async def test_claude_code_denial_uses_fresh_session_agent_mode(tmp_path: Path) -> None:
    initial = SessionSummary(
        id="s-cc",
        title="Test",
        workspace_path=str(tmp_path),
        agent_id="claude",
        model_id="default",
        agent_mode="agent",
        created_at=utc_now(),
        updated_at=utc_now(),
    )
    current = initial

    class FakeTurn:
        session = initial
        folder = str(tmp_path)

        async def session_now(self) -> SessionSummary:
            return current

        def has_step(self, _id: str) -> bool:
            return False

        def parent_of(self, _id: str) -> str | None:
            return None

        async def step(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def may(self, *args: Any, **kwargs: Any) -> bool:
            nonlocal current
            # Mode switched to "ask" while waiting for approval.
            current = current.model_copy(update={"agent_mode": "ask"})
            return False

    from collections import defaultdict

    driver = claude_code.ClaudeCode.__new__(claude_code.ClaudeCode)
    driver._turn = FakeTurn()  # type: ignore[assignment]
    driver._commands = {}
    driver._actual_mode = "default"
    driver._told = defaultdict(asyncio.Event)
    driver._told["t1"].set()
    driver._parent_owned = set()
    driver._child_parents = {}
    driver._helper_names = {}
    driver._provisional = set()
    driver._note_step = AsyncMock()  # type: ignore[method-assign]

    reply = await driver._decide("Bash", {"command": "echo hi"}, "t1")
    assert reply["behavior"] == "deny"
    assert reply["message"] == claude_code._LOOK_ONLY


# ---------------------------------------------------------------------------
# Terminal setup_folder cleanup + deque pending_chunks
# ---------------------------------------------------------------------------


async def test_terminal_cleans_setup_folder_on_spawn_failure_and_uses_deque(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    created_dirs: list[Path] = []
    real_tempdir = terminal.tempfile.TemporaryDirectory

    class TrackedTempDir(real_tempdir):  # type: ignore[misc]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            created_dirs.append(Path(self.name))

    monkeypatch.setattr(terminal.tempfile, "TemporaryDirectory", TrackedTempDir)
    monkeypatch.setattr(terminal.subprocess, "Popen", MagicMock(side_effect=OSError("spawn failed")))

    tracker = terminal._SecretTracker([str(tmp_path)])
    # On Windows the console starts the shell, and that finds none here.
    wrong = pytest.raises(terminal.TerminalError) if sys.platform == "win32" else pytest.raises(OSError, match="spawn failed")
    with wrong:
        terminal.TerminalSession(
            terminal_id="t1",
            session_id="s1",
            cwd=str(tmp_path),
            project_root=str(tmp_path),
            title="Setup",
            cols=80,
            rows=24,
            log_path=tmp_path / "t1.log",
            shell_path="/bin/sh",
            setup_command="echo hi",
            tracker=tracker,
            loop=asyncio.get_running_loop(),
        )
    assert len(created_dirs) == 1
    assert not created_dirs[0].exists()

    # Restore Popen and verify _pending_chunks is a deque draining FIFO.
    monkeypatch.undo()
    term = terminal.TerminalSession(
        terminal_id="t2",
        session_id="s1",
        cwd=str(tmp_path),
        project_root=str(tmp_path),
        title="Shell",
        cols=80,
        rows=24,
        log_path=tmp_path / "t2.log",
        shell_path=SHELL,
        tracker=tracker,
        loop=asyncio.get_running_loop(),
    )
    try:
        assert isinstance(term._pending_chunks, deque)
        processed: list[bytes] = []
        term._process_chunk = processed.append  # type: ignore[method-assign]
        term._pending_chunks.extend([b"one", b"two", b"three"])
        term._drain_pending_chunks()
        assert processed == [b"one", b"two", b"three"]
    finally:
        await term.close(remove_log=True)


# ---------------------------------------------------------------------------
# PermissionBridge cancelled work guard
# ---------------------------------------------------------------------------


async def test_bridge_handles_cancelled_work_task_cleanly() -> None:
    async def cancelled_reply(_msg: dict[str, Any]) -> dict[str, Any]:
        raise asyncio.CancelledError

    b = bridge.PermissionBridge(lambda *_: asyncio.sleep(0))  # type: ignore[arg-type]
    b._reply = cancelled_reply  # type: ignore[method-assign]
    await b.start()
    try:
        assert b._server is not None
        port = b._server.sockets[0].getsockname()[1]
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        try:
            body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode()
            req = (
                f"POST /mcp HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{port}\r\n"
                f"Authorization: {b._authorization}\r\n"
                f"Content-Length: {len(body)}\r\n\r\n"
            ).encode() + body
            writer.write(req)
            await writer.drain()
            raw = await asyncio.wait_for(reader.read(), timeout=3.0)
            assert raw.startswith(b"HTTP/1.1 200 OK")
            # Stream closed cleanly without sending a bogus JSON-RPC payload or crashing.
            assert b"event: message" not in raw
        finally:
            writer.close()
            await writer.wait_closed()
    finally:
        await b.close()


# ---------------------------------------------------------------------------
# WorkSteps._switch calls notify_session_updated(model_or_agent_changed=True)
# ---------------------------------------------------------------------------


async def test_work_steps_switch_notifies_model_or_agent_changed(tmp_path: Path) -> None:
    db = Database(tmp_path / "ws.db")
    await db.init()
    session = await db.create_session(
        title="Handover",
        workspace_path=str(tmp_path),
        agent_id="claude",
        model_id="opus",
    )
    runner = AgentRunner(
        db=db,
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        broadcaster=SessionBroadcaster(),
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    rev_before = runner._rt(session.id).model_revision

    class FakeSending:
        def __init__(self) -> None:
            self.started = True
            self.failed = False
            self.message_id = None

        def __enter__(self) -> FakeSending:
            return self

        def __exit__(self, *args: Any) -> None:
            pass

    keeper = MagicMock()
    keeper.record_of.return_value = None
    keeper.live.return_value = SimpleNamespace(handover=None, attempted_agents=[], auto_switches=0)
    keeper.is_paused.return_value = False
    keeper.sending.return_value = FakeSending()

    runner.finish_before_switch = AsyncMock()  # type: ignore[method-assign]
    runner.handle_user_message = AsyncMock()  # type: ignore[method-assign]
    runner.agents.offers_model = MagicMock(return_value=True)  # type: ignore[method-assign]

    steps = WorkSteps(runner, keeper, AsyncMock(return_value="gpt-5"))
    await steps._switch(
        session,
        target_agent="codex",
        target_name="Codex",
        clean=True,
        auto=False,
        model="gpt-5",
    )
    assert runner._rt(session.id).model_revision == rev_before + 1


# ---------------------------------------------------------------------------
# EarlyStart expiry task tracking and shutdown cleanup
# ---------------------------------------------------------------------------


async def test_early_start_tracks_expiry_tasks_and_cleans_on_shutdown(tmp_path: Path) -> None:
    runner = MagicMock()
    es = early.EarlyStart(runner)
    started = asyncio.Event()
    cancelled = False

    async def slow_expire(_slot: Any) -> None:
        nonlocal cancelled
        started.set()
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            cancelled = True
            raise

    es._expire = slow_expire  # type: ignore[method-assign]
    slot = SimpleNamespace(timer=None, task=None, driver=None, ref=None, place=None, session=None)
    es._schedule_expire(slot)  # type: ignore[arg-type]
    await asyncio.wait_for(started.wait(), timeout=2.0)
    assert len(es._expiry_tasks) == 1
    await es.shutdown()
    assert cancelled
    assert not es._expiry_tasks


# ---------------------------------------------------------------------------
# AgentTurn._begin_message sets _saved_at & skips immediate streaming DB write
# ---------------------------------------------------------------------------


async def test_agent_turn_begin_message_skips_first_delta_db_write_and_defers_fts(
    tmp_path: Path,
) -> None:
    db = Database(tmp_path / "turn.db")
    await db.init()
    session = await db.create_session(title="Turn", workspace_path=str(tmp_path), model_id="default")
    runner = AgentRunner(
        db=db,
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        broadcaster=SessionBroadcaster(),
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    update_calls: list[bool] = []
    real_update = db.update_message

    async def spy_update(msg: ChatMessage, *, index_search: bool = True) -> None:
        update_calls.append(index_search)
        await real_update(msg, index_search=index_search)

    db.update_message = spy_update  # type: ignore[method-assign]

    turn = AgentTurn(runner, session, "run-1")
    await turn.say("Hello ")
    # First delta should NOT trigger an immediate DB write because _begin_message set _saved_at.
    assert update_calls == []

    # Simulate elapsed save interval: periodic flush uses index_search=False.
    turn._saved_at = time.monotonic() - 10.0
    await turn.say("world")
    assert update_calls == [False]

    # Final save uses index_search=True.
    await turn.end_message()
    assert update_calls == [False, True]


# ---------------------------------------------------------------------------
# _stream_llm_step O(N) chunk accumulation and materialization
# ---------------------------------------------------------------------------


async def test_stream_llm_step_materializes_on_end_and_cancel(tmp_path: Path) -> None:
    db = Database(tmp_path / "stream.db")
    await db.init()
    session = await db.create_session(title="Stream", workspace_path=str(tmp_path), model_id="default")
    runner = AgentRunner(
        db=db,
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        broadcaster=SessionBroadcaster(),
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    msg = ChatMessage(id="m1", session_id=session.id, role="assistant", content="", created_at=utc_now())

    seen_during_stream: list[str] = []

    async def stream_events() -> AsyncIterator[StreamEvent]:
        yield StreamEvent(kind="reasoning_delta", text="plan ")
        yield StreamEvent(kind="reasoning_delta", text="step")
        yield StreamEvent(kind="content_delta", text="hello ")
        seen_during_stream.append(msg.content)
        yield StreamEvent(kind="content_delta", text="world")
        yield StreamEvent(kind="done", finish_reason="stop")

    result = await runner._stream_llm_step(
        session=session,
        assistant_msg=msg,
        events_of=stream_events,
    )
    # Content was not joined on every token during streaming, but materialized on completion.
    assert seen_during_stream == [""]
    assert msg.reasoning_content == "plan step"
    assert msg.content == "hello world"
    assert result.finish_reason == "stop"

    # Also verify cancellation materializes partial text in finally.
    msg2 = ChatMessage(id="m2", session_id=session.id, role="assistant", content="", created_at=utc_now())
    got_chunk = asyncio.Event()

    async def slow_stream() -> AsyncIterator[StreamEvent]:
        yield StreamEvent(kind="content_delta", text="partial ")
        got_chunk.set()
        await asyncio.sleep(10)
        yield StreamEvent(kind="done", finish_reason="stop")

    task = asyncio.create_task(
        runner._stream_llm_step(session=session, assistant_msg=msg2, events_of=slow_stream)
    )
    await asyncio.wait_for(got_chunk.wait(), timeout=2.0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert msg2.content == "partial "


# ---------------------------------------------------------------------------
# AcpAgent._follow_mode wakes immediately via settings_event
# ---------------------------------------------------------------------------


async def test_acp_follow_mode_wakes_immediately_on_settings_event(tmp_path: Path) -> None:
    assert acp.FOLLOW_EVERY >= 5.0
    db = Database(tmp_path / "acp.db")
    await db.init()
    session = await db.create_session(
        title="ACP",
        workspace_path=str(tmp_path),
        agent_id="antigravity",
        model_id="default",
        agent_mode="agent",
    )
    runner = AgentRunner(
        db=db,
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        broadcaster=SessionBroadcaster(),
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    turn = AgentTurn(runner, session, "run-acp")
    settled_modes: list[str] = []
    settled_event = asyncio.Event()

    driver = acp.AcpAgent.__new__(acp.AcpAgent)
    driver._turn = turn
    driver._peer = None
    driver._session_id = "acp-1"

    async def fake_settle(fresh: SessionSummary) -> None:
        settled_modes.append(fresh.agent_mode)
        settled_event.set()

    driver._settle_mode = fake_settle  # type: ignore[method-assign]
    runner.settings_event(session.id).clear()
    task = asyncio.create_task(driver._follow_mode())
    try:
        await asyncio.sleep(0.02)
        assert not settled_modes
        started = time.monotonic()
        await db.update_session(session.id, agent_mode="auto")
        runner.notify_settings_changed(session.id)
        await asyncio.wait_for(settled_event.wait(), timeout=1.0)
        assert time.monotonic() - started < 1.0
        assert settled_modes == ["auto"]
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


# ---------------------------------------------------------------------------
# CommandRegistry.finished offloaded to worker thread in agents/process & mcp_client
# ---------------------------------------------------------------------------


async def test_command_registry_finished_offloaded_in_agent_process_and_mcp_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    main_tid = threading.get_ident()
    finished_threads: list[tuple[int, int]] = []
    registry = CommandRegistry(tmp_path / "cmds.json")
    real_finished = registry.finished

    def spy_finished(pid: int) -> None:
        finished_threads.append((pid, threading.get_ident()))
        real_finished(pid)

    monkeypatch.setattr(registry, "finished", spy_finished)
    monkeypatch.setattr(CommandRegistry, "_shared", registry)

    proc = await agent_process.AgentProcess.start(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        cwd=str(tmp_path),
        env=dict(os.environ),
    )
    agent_pid = proc._process.pid
    await proc.stop(patience=0.5)
    assert any(pid == agent_pid and tid != main_tid for pid, tid in finished_threads)

    client = mcp_client.StdioMcpClient(
        sys.executable,
        ["-c", "import time; time.sleep(30)"],
        env={},
        cwd=str(tmp_path),
    )
    subproc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        "import time; time.sleep(30)",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
    )
    client._proc = subproc
    mcp_pid = subproc.pid
    await client.close()
    assert any(pid == mcp_pid and tid != main_tid for pid, tid in finished_threads)


def test_open_listening_sockets_does_not_stall_on_second_bind_and_detects_taken_port() -> None:
    import socket
    import time

    from hypergravity_server.lifecycle import PortInUseError, open_listening_sockets

    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()

    started = time.perf_counter()
    local, net = open_listening_sockets("0.0.0.0", port)
    elapsed = time.perf_counter() - started
    try:
        assert net is not None
        assert elapsed < 0.25, f"open_listening_sockets stalled for {elapsed:.3f}s"
        local.listen(1)
        with pytest.raises(PortInUseError):
            open_listening_sockets("0.0.0.0", port)
    finally:
        local.close()
        if isinstance(net, list):
            for sock in net:
                sock.close()
        elif net is not None:
            net.close()


def test_open_listening_sockets_linux_wildcard_conflict_falls_back_to_concrete_hosts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import socket

    from hypergravity_server import lifecycle

    created: list[tuple[str, int]] = []

    class FakeSocket:
        def __init__(self, host: str, port: int) -> None:
            self.host, self.port = host, port
            self.closed = False

        def close(self) -> None:
            self.closed = True

    def fake_open(host: str, port: int, *, check_loopback: bool = True) -> Any:
        created.append((host, port))
        if host == "0.0.0.0":
            raise lifecycle.PortInUseError(port)
        return FakeSocket(host, port)

    monkeypatch.setattr(lifecycle.sys, "platform", "linux")
    monkeypatch.setattr(lifecycle.os, "name", "posix")
    monkeypatch.setattr(lifecycle, "open_listening_socket", fake_open)
    monkeypatch.setattr(lifecycle, "_non_loopback_bind_hosts", lambda: ["192.0.2.10", "100.64.0.5"])

    local, net = lifecycle.open_listening_sockets("0.0.0.0", 8765)
    assert isinstance(local, FakeSocket) and local.host == "127.0.0.1"
    assert isinstance(net, list) and [s.host for s in net] == ["192.0.2.10", "100.64.0.5"]


async def test_door_accepts_multiple_network_sockets() -> None:
    import socket

    from hypergravity_server.before import Before
    from hypergravity_server.devices import Devices
    from hypergravity_server.door import Door

    cfg = ServerConfig(token="t" * 32)
    door = Door(MagicMock(), Devices(cfg), Before(cfg))
    socks = []
    for _ in range(2):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.bind(("127.0.0.1", 0))
        socks.append(s)
    try:
        await door.open(socks)
        assert len(door._servers) == 2
        assert door._server is door._servers[0]
    finally:
        door.close()
        for s in socks:
            s.close()


def test_hardware_telemetry_parses_nvidia_linux_drm_and_windows_gpus(tmp_path: Path) -> None:
    from hypergravity_server import hardware

    nvidia = hardware.parse_nvidia_smi(
        "NVIDIA GeForce RTX 4090, 24564, 4096, 20468\n"
        "NVIDIA GeForce RTX 4090, 24564, 2048, 22516\n"
    )
    assert len(nvidia) == 2
    assert nvidia[0]["vendor"] == "nvidia"
    assert nvidia[0]["backend"] == "cuda"
    summary = hardware.summarize_hardware(
        os_id="windows",
        os_name="Windows 11",
        arch="x86_64",
        cpu="AMD Ryzen 9 7950X",
        mem={"memory_total_gb": 64.0, "memory_used_gb": 20.0, "memory_available_gb": 44.0, "swap_used_gb": 0.0},
        gpus=nvidia,
    )
    assert summary["memory_unified"] is False
    assert summary["gpu_name"] == "2x NVIDIA GeForce RTX 4090"
    assert summary["gpu_count"] == 2
    assert summary["gpu_memory_total_gb"] == round(nvidia[0]["memory_total_gb"] * 2, 2)
    assert summary["gpu_memory_available_gb"] > 40.0

    # Linux DRM sysfs parsing for AMD discrete GPUs.
    card_dev = tmp_path / "card0" / "device"
    card_dev.mkdir(parents=True)
    (card_dev / "vendor").write_text("0x1002\n", encoding="utf-8")
    (card_dev / "product_name").write_text("AMD Radeon RX 7900 XTX\n", encoding="utf-8")
    (card_dev / "mem_info_vram_total").write_text(str(24 * 1024**3), encoding="utf-8")
    (card_dev / "mem_info_vram_used").write_text(str(6 * 1024**3), encoding="utf-8")
    drm_gpus = hardware.discover_linux_drm_gpus(tmp_path)
    assert len(drm_gpus) == 1
    assert drm_gpus[0]["vendor"] == "amd"
    assert drm_gpus[0]["backend"] == "rocm"
    assert drm_gpus[0]["memory_total_gb"] == 24.0
    assert drm_gpus[0]["memory_available_gb"] == 18.0

    # Windows registry entries skip Microsoft Basic Display and keep 64-bit VRAM.
    win_gpus = hardware.parse_windows_gpu_entries(
        [
            {"name": "Microsoft Basic Display Adapter", "provider": "Microsoft", "memory_bytes": 0},
            {"name": "AMD Radeon RX 7900 XTX", "provider": "AMD", "memory_bytes": 24 * 1024**3},
            {"name": "Intel(R) UHD Graphics 770", "provider": "Intel", "memory_bytes": 128 * 1024**2},
        ]
    )
    assert len(win_gpus) == 2
    assert win_gpus[0]["name"] == "AMD Radeon RX 7900 XTX"
    assert win_gpus[0]["memory_total_gb"] == 24.0


def test_fit_uses_discrete_gpu_vram_on_pc(monkeypatch: pytest.MonkeyPatch) -> None:
    from hypergravity_server.localmodels import fit

    # On Windows the driver says itself how much there is (`test_perigee_hip.py`).
    monkeypatch.setattr(fit, "_limit", None)
    monkeypatch.setattr(fit.sys, "platform", "linux")
    monkeypatch.setattr(fit, "get_total_memory_bytes", lambda: 64 * fit.GIB)
    monkeypatch.setattr(
        fit,
        "get_memory_telemetry",
        lambda: {"memory_total_gb": 64.0, "memory_used_gb": 20.0, "memory_available_gb": 44.0, "swap_used_gb": 0.0},
    )
    monkeypatch.setattr(
        fit,
        "get_hardware_telemetry",
        lambda **_kw: {
            "memory_unified": False,
            "gpu_memory_total_gb": 24.0,
            "gpu_memory_available_gb": 19.0,
        },
    )
    limit = fit.graphics_limit()
    assert limit == int(24.0 * fit.GIB * 0.90)
    room = fit.room_now()
    assert room.limit == limit
    assert abs(room.free - (19 * fit.GIB - 256 * fit.MIB)) < 1024 * 1024
    monkeypatch.setattr(fit, "_limit", None)


def test_hardware_hybrid_pc_does_not_sum_cross_vendor_vram_and_handles_commas() -> None:
    from hypergravity_server import hardware

    parsed = hardware.parse_nvidia_smi("NVIDIA RTX A6000, PCIe, 49140, 8192, 40948\n")
    assert len(parsed) == 1
    assert parsed[0]["name"] == "NVIDIA RTX A6000, PCIe"
    assert parsed[0]["memory_total_gb"] == round(49140 / 1024.0, 2)

    hybrid = hardware.summarize_hardware(
        os_id="windows",
        os_name="Windows 11",
        arch="x86_64",
        cpu="AMD Ryzen 9 7940HS",
        mem={"memory_total_gb": 32.0, "memory_used_gb": 12.0, "memory_available_gb": 20.0, "swap_used_gb": 0.0},
        gpus=[
            {
                "name": "NVIDIA GeForce RTX 4070",
                "vendor": "nvidia",
                "backend": "cuda",
                "memory_total_gb": 12.0,
                "memory_used_gb": 2.0,
                "memory_available_gb": 10.0,
                "unified": False,
            },
            {
                "name": "AMD Radeon 780M Graphics",
                "vendor": "amd",
                "backend": "vulkan",
                "memory_total_gb": 4.0,
                "memory_used_gb": None,
                "memory_available_gb": None,
                "unified": False,
            },
        ],
    )
    assert hybrid["gpu_vendor"] == "nvidia"
    assert hybrid["gpu_backend"] == "cuda"
    assert hybrid["gpu_count"] == 1
    assert hybrid["gpu_name"] == "NVIDIA GeForce RTX 4070"
    assert hybrid["gpu_memory_total_gb"] == 12.0
    assert hybrid["gpu_memory_used_gb"] == 2.0
    assert hybrid["gpu_memory_available_gb"] == 10.0


def test_update_paths_normalizes_windows_backslashes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hypergravity_server import update_paths

    cfg = tmp_path / "config.json"
    db = tmp_path / "hypergravity.db"
    cfg.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(update_paths, "get_config_path", lambda: cfg)
    monkeypatch.setattr(update_paths, "get_db_path", lambda: db)
    update_paths._settings.cache_clear()
    update_paths._embedded.cache_clear()

    win_style_cmd = "type " + str(cfg).replace("/", "\\")
    assert update_paths.mentions(win_style_cmd, str(tmp_path)) is True
    assert update_paths._name(r"C:\Users\dev\.hypergravity\config.json") == "c:/users/dev/.hypergravity/config.json"


def test_pairing_code_includes_os_and_omits_loopback_lan_when_relay_present(tmp_path: Path) -> None:
    from urllib.parse import parse_qs, urlparse
    from hypergravity_server import pairing
    from hypergravity_server.config import load_or_create_config
    from hypergravity_server.devices import Devices

    cfg = load_or_create_config(tmp_path / "config.json")
    devices = Devices(cfg)
    code = pairing.new_pairing_code(
        cfg,
        devices,
        {
            "lan_url": "http://127.0.0.1:8765",
            "tailscale_url": None,
            "wormhole_url": "https://oovra-relay.pages.dev",
            "hostname": "dev-pc",
            "server_id": cfg.server_id,
        },
    )
    params = parse_qs(urlparse(str(code["pairing_uri"])).query, keep_blank_values=True)
    assert params["os"] == [pairing.normalize_os()]
    assert params["lan"] == [""]

