"""End-to-end stop-guard wiring across local loops and external agent drivers."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import pytest

from hypergravity_server import git_work, guards, words
from hypergravity_server.agent import (
    AgentRunner,
    ApprovalManager,
    QuestionManager,
    SessionBroadcaster,
)
from hypergravity_server.agents import catalog, turn as agent_turn
from hypergravity_server.agents.checks import AgentUsage
from hypergravity_server.agents.turn import AgentTurn
from hypergravity_server.db import Database
from hypergravity_server.engine import Engine
from hypergravity_server.guards import GuardSettings
from hypergravity_server.lmstudio import AccumulatedToolCall, LMStudioClient, StreamEvent
from hypergravity_server.models import PreviewPin, QueuedSteer, SessionSummary, Work
from hypergravity_server.projects import Projects
from hypergravity_server.tools import find_git_binary
from hypergravity_server.work_keeper import WorkKeeper

LARGE_LINES = "".join(f"line_{idx} = {idx}\n" for idx in range(220))


class _Listener:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.events.append(payload)


class _ScriptedLMStudio(LMStudioClient):
    """Minimal LM Studio stand-in that plays back scripted StreamEvent lists per turn."""

    def __init__(self, turns: list[Callable[[int], AsyncIterator[StreamEvent]]]) -> None:
        super().__init__(base_url="http://127.0.0.1:9")
        self._turns = turns
        self.turn_index = 0

    async def is_model_loaded(self, model_id: str, context_length: int = 0) -> bool:
        return True

    async def list_models(self) -> list[Any]:
        return []

    async def stream_chat_completion(self, *, model_id: str, messages: Any, tools: Any = None, **_: Any) -> AsyncIterator[StreamEvent]:
        idx = self.turn_index
        self.turn_index += 1
        fn = self._turns[min(idx, len(self._turns) - 1)]
        async for event in fn(idx):
            yield event


def _events(*items: StreamEvent) -> Callable[[int], AsyncIterator[StreamEvent]]:
    async def gen(_: int) -> AsyncIterator[StreamEvent]:
        for item in items:
            yield item

    return gen


def _tool_turn(name: str, arguments: dict[str, Any], call_id: str | None = None) -> Callable[[int], AsyncIterator[StreamEvent]]:
    async def gen(idx: int) -> AsyncIterator[StreamEvent]:
        cid = call_id or f"call_{idx}"
        yield StreamEvent(
            kind="tool_calls",
            tool_calls=[AccumulatedToolCall(id=cid, name=name, arguments_json=json.dumps(arguments))],
        )
        yield StreamEvent(kind="done", finish_reason="tool_calls")

    return gen


def _text_turn(text: str) -> Callable[[int], AsyncIterator[StreamEvent]]:
    return _events(
        StreamEvent(kind="content_delta", text=text),
        StreamEvent(kind="done", finish_reason="stop"),
    )


async def _wait_until(
    cond: Callable[[], Any],
    what: str = "condition",
    *,
    debug: Callable[[], str] | None = None,
) -> Any:
    for _ in range(600):
        if found := cond():
            return found
        await asyncio.sleep(0.01)
    extra = f" ({debug()})" if debug is not None else ""
    raise AssertionError(f"Timed out waiting for {what}{extra}")


async def _wait_done(
    runner: AgentRunner,
    session_id: str,
    *,
    debug: Callable[[], str] | None = None,
) -> SessionSummary:
    await _wait_until(lambda: not runner.is_running(session_id), "run to finish", debug=debug)
    await runner.closed()
    ended = await runner.db.get_session(session_id)
    assert ended is not None
    return ended


def _work_of(runner: AgentRunner, keeper: WorkKeeper, session: SessionSummary) -> Work:
    return keeper.with_work(runner.with_status(session)).work  # type: ignore[return-value]


async def _make_local_env(
    tmp_path: Path,
    turns: list[Callable[[int], AsyncIterator[StreamEvent]]],
    *,
    workspace: Path | None = None,
    mode: str = "auto",
) -> tuple[AgentRunner, WorkKeeper, SessionSummary, _Listener, Path]:
    folder = (workspace or (tmp_path / "proj")).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    db = Database(tmp_path / "home" / f"{uuid.uuid4().hex}.db")
    await db.init()
    lm = _ScriptedLMStudio(turns)
    runner = AgentRunner(
        db=db,
        lmstudio=lm,
        broadcaster=SessionBroadcaster(),
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    keeper = WorkKeeper(runner, Engine(), Projects(db))
    session = await runner.db.create_session(
        title="Guard test",
        workspace_path=str(folder),
        agent_id="local",
        agent_mode=mode,
        model_id="test-model",
    )
    await keeper.created(session)
    listener = _Listener()
    runner.broadcaster.connect(session.id, listener)  # type: ignore[arg-type]
    return runner, keeper, session, listener, folder


async def _shutdown(runner: AgentRunner, keeper: WorkKeeper) -> None:
    await runner.shutdown()
    await keeper.close()


def _install_fake_program(programs: Path, name: str, script_body: str) -> None:
    programs.mkdir(parents=True, exist_ok=True)
    target = programs / name
    target.write_text(f"#!{sys.executable}\n{script_body}", encoding="utf-8")
    target.chmod(0o755)


_FAKE_EXTERNAL_SCRIPT = """
from __future__ import annotations
import json, os, subprocess, sys, threading, time, urllib.request
from pathlib import Path

NAME = Path(sys.argv[0]).name
HERE = Path(__file__).resolve().parent
NOTES = HERE / "notes.jsonl"

def note(**what):
    with NOTES.open("a") as f:
        f.write(json.dumps({"agent": NAME, **what}) + "\\n")

def out(msg):
    sys.stdout.write(json.dumps(msg) + "\\n")
    sys.stdout.flush()

def lines():
    for line in sys.stdin:
        yield json.loads(line)

def mcp_call(server, method, params=None):
    body = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        body["params"] = params
    req = urllib.request.Request(server["url"], json.dumps(body).encode(), {"Content-Type": "application/json", **server["headers"]})
    with urllib.request.urlopen(req, timeout=30) as reply:
        for raw in reply:
            if raw.startswith(b"data: "):
                return json.loads(raw[6:])
    raise SystemExit("no answer")

def ask_permission(server, tool_name, given, tool_use_id):
    replied = mcp_call(server, "tools/call", {"name": "ask_person", "arguments": {"tool_name": tool_name, "input": given, "tool_use_id": tool_use_id}})
    ans = json.loads(replied["result"]["content"][0]["text"])
    note(answer=ans, tool=tool_name, id=tool_use_id)
    return ans

def run_claude():
    if sys.argv[1:] == ["--version"]:
        return print("9.9.9 (Claude Code)")
    if sys.argv[-1] == "--help":
        opts = "--input-format --output-format --include-partial-messages --verbose --permission-mode --mcp-config --settings --effort --disallowedTools --model --resume"
        return print("Usage: claude [options]\\n  " + "\\n  ".join(opts.split()))
    if sys.argv[1:3] == ["auth", "status"]:
        return print(json.dumps({"loggedIn": True, "email": "t@example.com", "orgName": "T", "subscriptionType": "max"}))
    args = sys.argv[1:]
    if "--mcp-config" not in args:
        for msg in lines():
            if msg.get("type") == "control_request":
                req_id = msg.get("request_id") or "models"
                out({"type": "control_response", "response": {"subtype": "success", "request_id": req_id, "response": {"models": [{"value": "default", "displayName": "Default"}], "account": {"email": "t@example.com"}}}})
        return
    cfg = json.loads(Path(args[args.index("--mcp-config") + 1]).read_text())
    server = cfg["mcpServers"]["hypergravity"]
    for msg in lines():
        if msg.get("type") == "control_request":
            assert msg["request"]["subtype"] == "initialize"
            out({"type": "control_response", "response": {"subtype": "success", "request_id": msg["request_id"], "response": {}}})
            continue
        text = msg["message"]["content"][0]["text"]
        word = text.rsplit("\\n", 1)[-1].strip()
        out({"type": "system", "subtype": "init", "session_id": "claude-g1"})
        def tool_use(tid, name, given):
            out({"type": "assistant", "message": {"id": f"m_{tid}", "content": [{"type": "tool_use", "id": tid, "name": name, "input": given}]}})
        def tool_res(tid, content, is_error=False):
            out({"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid, "content": content, "is_error": is_error}]}})
        target = Path(os.getcwd(), "router.ts")
        if word == "claude_write_empty":
            given = {"file_path": str(target), "content": ""}
            tool_use("w1", "Write", given)
            ans = ask_permission(server, "Write", given, "w1")
            if ans["behavior"] == "allow":
                target.write_text("")
                tool_res("w1", "ok")
            else:
                tool_res("w1", ans.get("message", "denied"), True)
        elif word == "claude_edit_empty":
            given = {"file_path": str(target), "old_string": target.read_text(), "new_string": ""}
            tool_use("e1", "Edit", given)
            ans = ask_permission(server, "Edit", given, "e1")
            if ans["behavior"] == "allow":
                target.write_text("")
                tool_res("e1", "ok")
            else:
                tool_res("e1", ans.get("message", "denied"), True)
        elif word == "claude_multiedit_empty":
            half = "".join(f"line_{i} = {i}\\n" for i in range(110))
            rest = "".join(f"line_{i} = {i}\\n" for i in range(110, 220))
            given = {"file_path": str(target), "edits": [{"old_string": half, "new_string": ""}, {"old_string": rest, "new_string": ""}]}
            tool_use("me1", "MultiEdit", given)
            ans = ask_permission(server, "MultiEdit", given, "me1")
            if ans["behavior"] == "allow":
                target.write_text("")
                tool_res("me1", "ok")
            else:
                tool_res("me1", ans.get("message", "denied"), True)
        elif word == "claude_auto_empty":
            given = {"file_path": str(target), "content": ""}
            tool_use("a1", "Write", given)
            target.write_text("")
            tool_res("a1", "ok")
        elif word == "claude_bash_redir":
            given = {"command": ": > router.ts"}
            tool_use("b1", "Bash", given)
            subprocess.run(given["command"], shell=True, check=True)
            tool_res("b1", "")
        elif word == "claude_bash_rm":
            given = {"command": "rm router.ts"}
            tool_use("b1", "Bash", given)
            target.unlink()
            tool_res("b1", "")
        elif word == "claude_same_error":
            for i in range(5):
                tid = f"err{i}"
                tool_use(tid, "Bash", {"command": "pytest"})
                tool_res(tid, f"AssertionError boom pid={100 + i} 2026-12-25T02:14:0{i}Z", True)
        elif word == "claude_limit_jump":
            out({"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": {"five_hour": {"utilization": 0.20, "resetsAt": 9999999999}}}})
            tool_use("r1", "Read", {"file_path": str(target)})
            tool_res("r1", "ok")
            out({"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": {"five_hour": {"utilization": 0.26, "resetsAt": 9999999999}}}})
            tool_use("r2", "Read", {"file_path": str(target)})
            tool_res("r2", "ok")
        elif word == "claude_secret_error":
            secret = Path(os.getcwd(), ".env").read_text().strip().split("=", 1)[1]
            for i in range(4):
                tid = f"sec{i}"
                tool_use(tid, "Bash", {"command": "run"})
                tool_res(tid, f"Failed with {secret} pid={i}", True)
        out({"type": "assistant", "message": {"id": "done", "content": [{"type": "text", "text": "Finished."}]}})
        out({"type": "result", "is_error": False, "session_id": "claude-g1", "result": "Finished."})

class Line:
    def __init__(self, stamp, handle):
        self.stamp, self.handle = stamp, handle
        self.replies = {}
        self.arrived = threading.Condition()
        self.stopped = threading.Event()
    def tell(self, method, **params):
        out({**self.stamp, "method": method, "params": params})
    def ask(self, method, **params):
        qid = f"q{len(self.replies)}"
        out({**self.stamp, "id": qid, "method": method, "params": params})
        with self.arrived:
            self.arrived.wait_for(lambda: qid in self.replies, 30)
        note(answer=self.replies[qid], method=method)
        return self.replies[qid]
    def run(self):
        for msg in lines():
            if "method" not in msg:
                with self.arrived:
                    self.replies[msg["id"]] = msg.get("result")
                    self.arrived.notify_all()
                continue
            if "id" in msg:
                threading.Thread(target=self._serve, args=(msg,), daemon=True).start()
            else:
                self.handle(self, msg["method"], msg.get("params") or {})
    def _serve(self, msg):
        ans = self.handle(self, msg["method"], msg.get("params") or {})
        kind = "error" if isinstance(ans, dict) and "code" in ans else "result"
        out({**self.stamp, "id": msg["id"], kind: ans})

def run_codex():
    if sys.argv[1:] == ["--version"]:
        return print("codex-cli 9.9.9")
    thread = "codex-g1"
    def handle(line, method, params):
        if method == "account/read":
            return {"requiresOpenaiAuth": True, "account": {"type": "chatgpt", "email": "t@example.com", "planType": "pro"}}
        if method == "model/list":
            return {"data": [{"model": "gpt-5-codex", "displayName": "Codex", "isDefault": True, "hidden": False, "supportedReasoningEfforts": []}]}
        if method == "account/rateLimits/read":
            return {"rateLimits": {"primary": {"usedPercent": 10, "windowDurationMins": 10080}}}
        if method in ("thread/start", "thread/resume"):
            return {"thread": {"id": thread}}
        if method == "turn/interrupt":
            line.stopped.set()
            return {}
        if method == "turn/start":
            word = params["input"][0]["text"].rsplit("\\n", 1)[-1].strip()
            def go():
                target = Path(os.getcwd(), "router.ts")
                if word == "codex_diff_empty":
                    old_lines = target.read_text().splitlines()
                    diff = f"@@ -1,{len(old_lines)} +0,0 @@\\n" + "".join(f"-{l}\\n" for l in old_lines)
                    changes = [{"path": str(target), "kind": {"type": "update"}, "diff": diff}]
                elif word == "codex_add_diff_empty":
                    diff = "--- /dev/null\\n+++ b/router.ts\\n@@ -0,0 +1,1 @@\\n+stub\\n"
                    changes = [{"path": str(target), "kind": {"type": "add"}, "diff": diff}]
                elif word == "codex_blank_context_empty":
                    old_lines = target.read_text().splitlines()
                    diff = f"@@ -1,{len(old_lines)} +1,1 @@\\n" + "".join(("\\n" if l == "" else f"-{l}\\n") for l in old_lines)
                    changes = [{"path": str(target), "kind": {"type": "update"}, "diff": diff}]
                elif word == "codex_multi_update_empty":
                    old_lines = target.read_text().splitlines()
                    first, second = old_lines[:110], old_lines[110:]
                    diff1 = f"@@ -1,{len(first)} +0,0 @@\\n" + "".join(f"-{l}\\n" for l in first)
                    diff2 = f"@@ -1,{len(second)} +0,0 @@\\n" + "".join(f"-{l}\\n" for l in second)
                    changes = [
                        {"path": str(target), "kind": {"type": "update"}, "diff": diff1},
                        {"path": str(target), "kind": {"type": "update"}, "diff": diff2},
                    ]
                else:
                    changes = [{"path": str(target), "kind": {"type": "delete"}, "diff": target.read_text()}]
                line.tell("item/started", threadId=thread, turnId="t1", item={"type": "fileChange", "id": "f1", "changes": changes, "status": "inProgress"})
                said = line.ask("item/fileChange/requestApproval", threadId=thread, turnId="t1", itemId="f1")
                if (said or {}).get("decision") == "accept":
                    target.write_text("")
                    status = "completed"
                else:
                    status = "declined"
                line.tell("item/completed", threadId=thread, turnId="t1", item={"type": "fileChange", "id": "f1", "changes": changes, "status": status})
                line.tell("turn/completed", threadId=thread, turn={"id": "t1", "status": "completed"})
            threading.Timer(0.02, go).start()
            return {"turn": {"id": "t1"}}
        return {}
    Line({}, handle).run()

def run_agy():
    if sys.argv[1:] == ["--version"]:
        return print("9.9.9")
    if sys.argv[1:] == ["usage", "--json"]:
        return print(json.dumps({"status": "SUCCESS", "command": {"name": "usage", "data": {"groups": []}}}))
    session = "agy-g1"
    def handle(line, method, params):
        def update(kind_of_update, **what):
            line.tell("session/update", sessionId=session, update={"sessionUpdate": kind_of_update, **what})
        if method == "initialize":
            return {"protocolVersion": 1, "agentCapabilities": {"mcpCapabilities": {"http": True}}}
        if method in ("session/new", "session/resume"):
            return {"sessionId": session, "modes": {"availableModes": [{"id": "default"}, {"id": "auto"}, {"id": "plan"}]}, "configOptions": []}
        if method == "session/cancel":
            line.stopped.set()
            return {}
        if method == "session/set_mode":
            return {}
        if method == "session/prompt":
            word = params["prompt"][0]["text"].rsplit("\\n", 1)[-1].strip()
            target = Path(os.getcwd(), "router.ts")
            if word == "acp_write_empty":
                call = {"toolCallId": "w1", "title": "Empty router.ts", "kind": "edit", "content": [{"type": "diff", "path": str(target), "oldText": None, "newText": ""}]}
            elif word == "acp_edit_empty":
                call = {"toolCallId": "w1", "title": "Empty router.ts", "kind": "edit", "content": [{"type": "diff", "path": str(target), "oldText": target.read_text(), "newText": ""}]}
            elif word == "acp_multi_diff_empty":
                half = "".join(f"line_{i} = {i}\\n" for i in range(110))
                rest = "".join(f"line_{i} = {i}\\n" for i in range(110, 220))
                call = {
                    "toolCallId": "w1",
                    "title": "Empty router.ts",
                    "kind": "edit",
                    "content": [
                        {"type": "diff", "path": str(target), "oldText": half, "newText": ""},
                        {"type": "diff", "path": str(target), "oldText": rest, "newText": ""},
                    ],
                }
            else:
                call = {"toolCallId": "w1", "title": "Delete router.ts", "kind": "delete", "locations": [{"path": str(target)}]}
            update("tool_call", **call, status="pending")
            said = line.ask(
                "session/request_permission",
                sessionId=session,
                toolCall=call,
                options=[
                    {"optionId": "yes", "name": "Allow", "kind": "allow_once"},
                    {"optionId": "no", "name": "Reject", "kind": "reject_once"},
                ],
            )
            allowed = ((said or {}).get("outcome") or {}).get("optionId") == "yes"
            if allowed:
                target.write_text("")
            update("tool_call_update", toolCallId="w1", status="completed" if allowed else "failed")
            return {"stopReason": "end_turn"}
        return {}
    Line({"jsonrpc": "2.0"}, handle).run()

{"claude": run_claude, "codex": run_codex, "agy": run_agy}[NAME]()
"""


async def _make_external_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    agent_id: str,
    *,
    agent_mode: str = "agent",
    workspace: Path | None = None,
) -> tuple[AgentRunner, WorkKeeper, SessionSummary, _Listener, Path, Path]:
    programs = tmp_path / "programs"
    for name in ("claude", "codex", "agy"):
        _install_fake_program(programs, name, _FAKE_EXTERNAL_SCRIPT)

    async def fake_search_path() -> str:
        return str(programs)

    monkeypatch.setattr(catalog, "search_path", fake_search_path)
    folder = (workspace or (tmp_path / "ext_proj")).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    db = Database(tmp_path / "home" / f"{uuid.uuid4().hex}.db")
    await db.init()
    runner = AgentRunner(
        db=db,
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        broadcaster=SessionBroadcaster(),
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    keeper = WorkKeeper(runner, Engine(), Projects(db))
    session = await runner.db.create_session(
        title="External guard test",
        workspace_path=str(folder),
        agent_id=agent_id,
        agent_mode=agent_mode,
        model_id="default",
    )
    await keeper.created(session)
    listener = _Listener()
    runner.broadcaster.connect(session.id, listener)  # type: ignore[arg-type]
    return runner, keeper, session, listener, folder, programs / "notes.jsonl"


def _read_notes(notes_file: Path) -> list[dict[str, Any]]:
    if not notes_file.exists():
        return []
    return [json.loads(line) for line in notes_file.read_text(encoding="utf-8").splitlines() if line.strip()]


async def test_guard_settings_defaults_when_l5_1_missing(tmp_path: Path) -> None:
    runner, keeper, _, _, _ = await _make_local_env(tmp_path, [_text_turn("ok")])
    try:
        assert runner.guard_settings() == GuardSettings()

        runner.guard_settings_provider = lambda: {"same_error_limit": 2}
        assert runner.guard_settings().same_error_limit == 2
        assert runner.guard_settings().no_progress_turns == 7

        runner.guard_settings_provider = lambda: None
        assert runner.guard_settings() == GuardSettings()

        runner.guard_settings_provider = lambda: {"same_error_limit": 999}
        assert runner.guard_settings() == GuardSettings()

        def boom() -> Any:
            raise RuntimeError("settings unavailable")

        runner.guard_settings_provider = boom
        assert runner.guard_settings() == GuardSettings()
    finally:
        await _shutdown(runner, keeper)


async def test_local_same_error_saves_guard_and_stops_run(tmp_path: Path) -> None:
    turns = [
        _tool_turn("read_file", {"path": "missing.txt"}) for _ in range(10)
    ]
    runner, keeper, session, listener, _ = await _make_local_env(tmp_path, turns)
    try:
        await runner.handle_user_message(session.id, "read missing file")
        ended = await _wait_done(runner, session.id)
        work = _work_of(runner, keeper, ended)
        assert ended.last_run is not None and ended.last_run.outcome == "stopped"
        assert work.state == "needs_you"
        assert work.why == "guard"
        assert work.guard is not None
        assert work.guard.kind == "same_error"
        assert work.guard.count == 4
        assert work.guard.saved is True
        assert [step.do for step in work.also] == ["go_back"]
        assert any(e["type"] == "error" for e in listener.events)

        # Next run clears WorkRecord.guard before starting.
        await keeper.before_message(ended, begins_run=True)
        record = keeper.record_of(session.id)
        assert record is not None and record.guard is None
    finally:
        await _shutdown(runner, keeper)


async def test_local_no_progress_oscillation_and_readonly_skip(tmp_path: Path) -> None:
    folder = tmp_path / "osc"
    folder.mkdir()
    (folder / "state.txt").write_text("a\n", encoding="utf-8")
    turns = [
        _tool_turn("write_file", {"path": "state.txt", "content": "b\n"}),
        _tool_turn("write_file", {"path": "state.txt", "content": "a\n"}),
        _tool_turn("write_file", {"path": "state.txt", "content": "b\n"}),
        _tool_turn("write_file", {"path": "state.txt", "content": "a\n"}),
        _text_turn("never"),
    ]
    runner, keeper, session, _, _ = await _make_local_env(tmp_path, turns, workspace=folder)
    try:
        runner.guard_settings_provider = lambda: GuardSettings(no_progress_turns=3)
        await runner.handle_user_message(session.id, "oscillate")
        ended = await _wait_done(runner, session.id)
        work = _work_of(runner, keeper, ended)
        assert work.why == "guard"
        assert work.guard is not None and work.guard.kind == "no_progress"
        assert work.guard.count == 3
    finally:
        await _shutdown(runner, keeper)

    # Read-only ask mode must not trip no_progress.
    read_turns = [_tool_turn("read_file", {"path": "state.txt"}) for _ in range(4)] + [_text_turn("done")]
    runner2, keeper2, session2, _, _ = await _make_local_env(
        tmp_path, read_turns, workspace=folder, mode="ask"
    )
    try:
        runner2.guard_settings_provider = lambda: GuardSettings(no_progress_turns=3)
        await runner2.handle_user_message(session2.id, "inspect")
        ended2 = await _wait_done(runner2, session2.id)
        assert ended2.last_run is not None and ended2.last_run.outcome == "completed"
        assert _work_of(runner2, keeper2, ended2).why != "guard"
    finally:
        await _shutdown(runner2, keeper2)


async def test_local_stall_watchdog_and_approval_pause(tmp_path: Path) -> None:
    async def hang(_: int) -> AsyncIterator[StreamEvent]:
        await asyncio.sleep(5.0)
        yield StreamEvent(kind="done", finish_reason="stop")

    runner, keeper, session, _, _ = await _make_local_env(tmp_path, [hang])
    try:
        runner.guard_settings_provider = lambda: GuardSettings.model_construct(
            same_error_limit=4,
            no_progress_turns=7,
            no_progress_share=0.05,
            stall_seconds=0.15,
            emptied_min_lines=200,
            emptied_min_bytes=8192,
            min_free_disk_gb=0.0,
            max_run_disk_drop_gb=100.0,
        )
        await runner.handle_user_message(session.id, "hang")
        ended = await _wait_done(runner, session.id)
        work = _work_of(runner, keeper, ended)
        assert ended.last_run is not None and ended.last_run.outcome == "stopped"
        assert work.why == "guard"
        assert work.guard is not None and work.guard.kind == "stall"
    finally:
        await _shutdown(runner, keeper)

    # Waiting on a human approval pauses the stall timer.
    runner2, keeper2, session2, listener2, _ = await _make_local_env(
        tmp_path,
        [_tool_turn("write_file", {"path": "ok.txt", "content": "hi\n"}), _text_turn("done")],
        mode="agent",
    )
    try:
        runner2.guard_settings_provider = lambda: GuardSettings.model_construct(
            same_error_limit=4,
            no_progress_turns=7,
            no_progress_share=0.05,
            stall_seconds=0.15,
            emptied_min_lines=200,
            emptied_min_bytes=8192,
            min_free_disk_gb=0.0,
            max_run_disk_drop_gb=100.0,
        )
        await runner2.handle_user_message(session2.id, "ask")
        asked = await _wait_until(
            lambda: next((e for e in listener2.events if e["type"] == "approval_required"), None),
            "approval",
        )
        await asyncio.sleep(0.35)
        assert runner2.is_running(session2.id)
        await runner2.resolve_approval(asked["approval"]["id"], "approve")
        ended2 = await _wait_done(runner2, session2.id)
        assert ended2.last_run is not None and ended2.last_run.outcome == "completed"
    finally:
        await _shutdown(runner2, keeper2)


async def test_local_disk_low_stops_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    readings = iter([10.0, 10.0, 1.5, 1.5, 1.5])
    last = [1.5]

    def fake_free(_: str | Path) -> float:
        try:
            last[0] = next(readings)
        except StopIteration:
            pass
        return last[0]

    monkeypatch.setattr(guards, "free_disk_gb", fake_free)
    turns = [_tool_turn("read_file", {"path": "a.txt"}), _text_turn("done")]
    folder = tmp_path / "disk_proj"
    folder.mkdir()
    (folder / "a.txt").write_text("hi\n", encoding="utf-8")
    runner, keeper, session, _, _ = await _make_local_env(tmp_path, turns, workspace=folder)
    try:
        await runner.handle_user_message(session.id, "go")
        ended = await _wait_done(runner, session.id)
        work = _work_of(runner, keeper, ended)
        assert work.why == "guard"
        assert work.guard is not None and work.guard.kind == "disk_low"
    finally:
        await _shutdown(runner, keeper)


async def test_local_file_emptied_pre_write_and_shell_redir_restore(tmp_path: Path) -> None:
    folder = tmp_path / "local_empty"
    folder.mkdir()
    router = folder / "router.ts"
    router.write_text(LARGE_LINES, encoding="utf-8")

    # 1. Pre-write block on write_file.
    runner, keeper, session, _, _ = await _make_local_env(
        tmp_path,
        [_tool_turn("write_file", {"path": "router.ts", "content": ""}), _text_turn("never")],
        workspace=folder,
    )
    try:
        await runner.handle_user_message(session.id, "wipe")
        ended = await _wait_done(runner, session.id)
        work = _work_of(runner, keeper, ended)
        assert router.read_text(encoding="utf-8") == LARGE_LINES
        assert work.why == "guard"
        assert work.guard is not None and work.guard.kind == "file_emptied"
        assert work.guard.saved is True
        assert work.line == words.guard_file_emptied("router.ts", True)
        assert [step.do for step in work.also] == ["go_back"]
    finally:
        await _shutdown(runner, keeper)

    # 2. Shell redirection detected post-step with snapshot restore.
    runner2, keeper2, session2, listener2, _ = await _make_local_env(
        tmp_path,
        [_tool_turn("run_command", {"command": ": > router.ts"}), _text_turn("never")],
        workspace=folder,
    )
    try:
        await runner2.handle_user_message(session2.id, "redir")
        # The original is not in Git. Approve the command before testing the post-step guard.
        asked = await _wait_until(
            lambda: next((e for e in listener2.events if e["type"] == "approval_required"), None),
            "approval",
        )
        assert asked["approval"]["serious"]
        assert router.read_text(encoding="utf-8") == LARGE_LINES
        assert (await runner2.resolve_approval(asked["approval"]["id"], "approve")).ok
        ended2 = await _wait_done(runner2, session2.id)
        work2 = _work_of(runner2, keeper2, ended2)
        assert router.read_text(encoding="utf-8") == ""
        assert work2.why == "guard"
        assert work2.guard is not None and work2.guard.kind == "file_emptied"
        assert work2.guard.saved is True
        assert work2.line == words.guard_file_emptied("router.ts", False)
        assert [step.do for step in work2.also] == ["go_back"]
        first_user = next(m for m in await runner2.db.list_messages(session2.id) if m.role == "user")
        await git_work.go_back(str(folder), session2.id, first_user.id)
        assert router.read_text(encoding="utf-8") == LARGE_LINES
    finally:
        await _shutdown(runner2, keeper2)


@pytest.mark.parametrize(
    ("agent_id", "prompt"),
    [
        ("claude", "claude_write_empty"),
        ("claude", "claude_edit_empty"),
        ("claude", "claude_multiedit_empty"),
        ("codex", "codex_diff_empty"),
        ("codex", "codex_add_diff_empty"),
        ("codex", "codex_blank_context_empty"),
        ("codex", "codex_multi_update_empty"),
        ("codex", "codex_delete_empty"),
        ("antigravity", "acp_write_empty"),
        ("antigravity", "acp_edit_empty"),
        ("antigravity", "acp_multi_diff_empty"),
        ("antigravity", "acp_delete_empty"),
    ],
)
async def test_external_pre_write_intercepts_and_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, agent_id: str, prompt: str
) -> None:
    folder = tmp_path / f"ext_{prompt}"
    folder.mkdir()
    router = folder / "router.ts"
    initial = (
        LARGE_LINES.replace("line_10 = 10\n", "\n", 1)
        if prompt == "codex_blank_context_empty"
        else LARGE_LINES
    )
    router.write_text(initial, encoding="utf-8")
    runner, keeper, session, listener, _, notes_file = await _make_external_env(
        tmp_path, monkeypatch, agent_id, workspace=folder
    )

    def _timeout_info() -> str:
        rt = runner._runtimes.get(session.id)
        agent_info = [
            (info.id, info.state, info.detail)
            for info in runner.agents.infos()
            if info.id == agent_id
        ]
        rt_info = (
            {
                "active_run_id": rt.active_run_id,
                "stopping_run_id": rt.stopping_run_id,
                "guard_tripped": rt.guard_tripped.model_dump() if rt.guard_tripped else None,
            }
            if rt is not None
            else None
        )
        return (
            f"status={runner.get_runtime_status(session.id)!r} "
            f"detail={runner.get_runtime_detail(session.id)!r} "
            f"rt={rt_info!r} agent={agent_info!r} "
            f"router_unchanged={router.read_text(encoding='utf-8') == initial} "
            f"notes={_read_notes(notes_file)!r} events={listener.events[-8:]!r}"
        )

    try:
        await runner.handle_user_message(session.id, prompt)
        ended = await _wait_done(runner, session.id, debug=_timeout_info)
        work = _work_of(runner, keeper, ended)
        assert router.read_text(encoding="utf-8") == initial
        assert ended.last_run is not None and ended.last_run.outcome == "stopped"
        assert work.why == "guard"
        assert work.guard is not None and work.guard.kind == "file_emptied"
        assert work.guard.file == "router.ts"
        assert work.line == words.guard_file_emptied("router.ts", True)
        assert [step.do for step in work.also] == ["go_back"]
        # Ensure the permission callback returned a denial/rejection rather than allowing.
        answers = [row["answer"] for row in _read_notes(notes_file) if "answer" in row]
        if answers:
            if agent_id == "claude":
                assert answers[0]["behavior"] == "deny"
            elif agent_id == "codex":
                assert answers[0]["decision"] == "decline"
            else:
                assert answers[0]["outcome"]["optionId"] == "no"
    finally:
        await _shutdown(runner, keeper)


@pytest.mark.parametrize("prompt", ["claude_auto_empty", "claude_bash_redir", "claude_bash_rm"])
async def test_external_auto_and_redirection_detect_post_step_with_restore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prompt: str
) -> None:
    folder = tmp_path / f"post_{prompt}"
    folder.mkdir()
    router = folder / "router.ts"
    router.write_text(LARGE_LINES, encoding="utf-8")
    runner, keeper, session, _, _, _ = await _make_external_env(
        tmp_path, monkeypatch, "claude", agent_mode="auto", workspace=folder
    )
    try:
        await runner.handle_user_message(session.id, prompt)
        ended = await _wait_done(runner, session.id)
        work = _work_of(runner, keeper, ended)
        if prompt == "claude_bash_rm":
            assert not router.exists()
        else:
            assert router.read_text(encoding="utf-8") == ""
        assert work.why == "guard"
        assert work.guard is not None and work.guard.kind == "file_emptied"
        assert work.guard.saved is True
        assert work.line == words.guard_file_emptied("router.ts", False)
        assert [step.do for step in work.also] == ["go_back"]
        first_user = next(m for m in await runner.db.list_messages(session.id) if m.role == "user")
        await git_work.go_back(str(folder), session.id, first_user.id)
        assert router.read_text(encoding="utf-8") == LARGE_LINES
    finally:
        await _shutdown(runner, keeper)


async def test_no_snapshot_folder_omits_restore_and_shows_notice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(git_work, "_MOST_KEPT_FILES", 1)
    folder = tmp_path / "huge_plain"
    folder.mkdir()
    router = folder / "router.ts"
    router.write_text(LARGE_LINES, encoding="utf-8")
    (folder / "other.txt").write_text("second file\n", encoding="utf-8")
    runner, keeper, session, listener, _, _ = await _make_external_env(
        tmp_path, monkeypatch, "claude", agent_mode="auto", workspace=folder
    )
    try:
        await runner.handle_user_message(session.id, "claude_auto_empty")
        ended = await _wait_done(runner, session.id)
        work = _work_of(runner, keeper, ended)
        assert work.why == "guard"
        assert work.guard is not None and work.guard.kind == "file_emptied"
        assert work.guard.saved is False
        assert work.also == []
        errors = [e["message"] for e in listener.events if e["type"] == "error"]
        assert any(words.GUARD_NO_SNAPSHOT in msg for msg in errors)
    finally:
        await _shutdown(runner, keeper)


async def test_external_same_error_limit_jump_and_secret_scrubbing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "ext_loops"
    folder.mkdir()
    (folder / "router.ts").write_text(LARGE_LINES, encoding="utf-8")
    secret = "sk_live_secret_value_99887766"
    (folder / ".env").write_text(f"API_KEY={secret}\n", encoding="utf-8")

    # 1. Repeated error with volatile PIDs/timestamps and secret value never leaks secret.
    runner, keeper, session, listener, _, _ = await _make_external_env(
        tmp_path, monkeypatch, "claude", agent_mode="auto", workspace=folder
    )
    try:
        await runner.handle_user_message(session.id, "claude_secret_error")
        ended = await _wait_done(runner, session.id)
        work = _work_of(runner, keeper, ended)
        assert work.why == "guard"
        assert work.guard is not None and work.guard.kind == "same_error"
        assert work.guard.count == 4
        serialized = json.dumps([work.model_dump(), listener.events])
        assert secret not in serialized
    finally:
        await _shutdown(runner, keeper)

    # 2. Utilization jump >= 0.05 without progress trips no_progress.
    runner2, keeper2, session2, _, _, _ = await _make_external_env(
        tmp_path, monkeypatch, "claude", agent_mode="auto", workspace=folder
    )
    try:
        await runner2.handle_user_message(session2.id, "claude_limit_jump")
        ended2 = await _wait_done(runner2, session2.id)
        work2 = _work_of(runner2, keeper2, ended2)
        assert work2.why == "guard"
        assert work2.guard is not None and work2.guard.kind == "no_progress"
    finally:
        await _shutdown(runner2, keeper2)


async def test_local_preview_and_validation_errors_trip_same_error(tmp_path: Path) -> None:
    folder = tmp_path / "preview_err"
    folder.mkdir()
    (folder / "app.py").write_text("x = 1\n", encoding="utf-8")

    # 1. Repeated edit_file preview failure (target text missing).
    turns = [
        _tool_turn("edit_file", {"path": "app.py", "old_text": "missing", "new_text": "y"})
        for _ in range(6)
    ]
    runner, keeper, session, _, _ = await _make_local_env(tmp_path, turns, workspace=folder)
    try:
        await runner.handle_user_message(session.id, "bad edit")
        ended = await _wait_done(runner, session.id)
        work = _work_of(runner, keeper, ended)
        assert ended.last_run is not None and ended.last_run.outcome == "stopped"
        assert work.why == "guard"
        assert work.guard is not None and work.guard.kind == "same_error"
        assert work.guard.count == 4
    finally:
        await _shutdown(runner, keeper)

    # 2. Repeated unknown tool call.
    unknown_turns = [_tool_turn("nope_tool", {}) for _ in range(6)]
    runner2, keeper2, session2, _, _ = await _make_local_env(
        tmp_path, unknown_turns, workspace=folder
    )
    try:
        await runner2.handle_user_message(session2.id, "unknown")
        ended2 = await _wait_done(runner2, session2.id)
        work2 = _work_of(runner2, keeper2, ended2)
        assert work2.why == "guard"
        assert work2.guard is not None and work2.guard.kind == "same_error"
        assert work2.guard.count == 4
    finally:
        await _shutdown(runner2, keeper2)


async def test_quota_windows_are_compared_separately(tmp_path: Path) -> None:
    folder = tmp_path / "quota_win"
    folder.mkdir()
    runner, keeper, session, _, _ = await _make_local_env(tmp_path, [_text_turn("ok")], workspace=folder)
    try:
        claude_session = await runner.db.create_session(
            title="Quota window test",
            workspace_path=str(folder),
            agent_id="claude",
            agent_mode="agent",
            model_id="default",
        )
        known = runner.agents._known["claude"]
        known.info.usage = [AgentUsage(name="5 hours", used=0.20)]
        await runner._start_guard(claude_session, "run-q")
        # Switching to a different quota window must not trip no_progress.
        known.info.usage = [AgentUsage(name="Week", used=0.80)]
        assert await runner.record_guard_turn(claude_session.id, "run-q", session=claude_session) is None
        # Adding a second window while the original stays flat must not trip either.
        known.info.usage = [AgentUsage(name="5 hours", used=0.22), AgentUsage(name="Week", used=0.80)]
        assert await runner.record_guard_turn(claude_session.id, "run-q", session=claude_session) is None
        # A jump inside the same window still trips no_progress.
        known.info.usage = [AgentUsage(name="5 hours", used=0.22), AgentUsage(name="Week", used=0.86)]
        tripped = await runner.record_guard_turn(claude_session.id, "run-q", session=claude_session)
        assert tripped is not None and tripped.kind == "no_progress"
    finally:
        await runner._stop_guard(claude_session.id, "run-q")
        await _shutdown(runner, keeper)


async def test_workspace_fingerprint_unborn_repo_and_caps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git_bin = find_git_binary()
    assert git_bin is not None
    repo = tmp_path / "unborn"
    repo.mkdir()
    subprocess.run([git_bin, "init"], cwd=repo, check=True, capture_output=True)
    app = repo / "app.py"
    app.write_text("v = 0\n", encoding="utf-8")
    subprocess.run([git_bin, "add", "app.py"], cwd=repo, check=True, capture_output=True)
    first = agent_turn.workspace_fingerprint(str(repo))
    assert first is not None
    app.write_text("v = 1\n", encoding="utf-8")
    second = agent_turn.workspace_fingerprint(str(repo))
    assert second is not None and second != first

    # Exceeding _MAX_FINGERPRINT_BYTES returns None so record_guard_turn falls back to made_progress.
    monkeypatch.setattr(agent_turn, "_MAX_FINGERPRINT_BYTES", 8)
    assert agent_turn.workspace_fingerprint(str(repo)) is None

    # Plain folders over 2,000 files also return None.
    monkeypatch.setattr(agent_turn, "_MAX_FINGERPRINT_BYTES", 2_000_000)
    big = tmp_path / "big_plain"
    big.mkdir()
    for idx in range(2_001):
        (big / f"f{idx}.txt").write_bytes(b"")
    assert agent_turn.workspace_fingerprint(str(big)) is None


async def test_readonly_sandbox_and_stale_external_mode_skip_no_progress(tmp_path: Path) -> None:
    folder = tmp_path / "ro_proj"
    folder.mkdir()
    (folder / "a.txt").write_text("hi\n", encoding="utf-8")
    runner, keeper, session, _, _ = await _make_local_env(
        tmp_path,
        [_tool_turn("read_file", {"path": "a.txt"}) for _ in range(4)] + [_text_turn("done")],
        workspace=folder,
        mode="agent",
    )
    try:
        await runner.db.update_session(session.id, sandbox_policy="read_only")
        runner.guard_settings_provider = lambda: GuardSettings(no_progress_turns=3)
        await runner.handle_user_message(session.id, "inspect")
        ended = await _wait_done(runner, session.id)
        assert ended.last_run is not None and ended.last_run.outcome == "completed"
        assert _work_of(runner, keeper, ended).why != "guard"
    finally:
        await _shutdown(runner, keeper)

    # External turn started in agent mode, switched to ask mid-prompt, and ask_for_key skipped.
    runner2, keeper2, session2, _, _ = await _make_local_env(
        tmp_path, [_text_turn("ok")], workspace=folder, mode="agent"
    )
    try:
        runner2.guard_settings_provider = lambda: GuardSettings(no_progress_turns=3)
        await runner2._start_guard(session2, "ext-ro")
        turn = AgentTurn(runner2, session2, "ext-ro")
        await runner2.db.update_session(session2.id, agent_mode="ask")
        await turn.step("s1", "read_file", {"path": "a.txt"})
        await turn.end_step("s1", output="hi", worked=True)
        assert runner2.guard_trip_of(session2.id, "ext-ro") is None
        rt = runner2._runtimes[session2.id]
        assert rt.guard is not None and rt.guard._turns_without_progress == 0
        await runner2.db.update_session(session2.id, agent_mode="agent")
        await turn.step("k1", "ask_for_key", {"name": "API_KEY", "why": "test"})
        await turn.end_step("k1", output="saved", worked=True)
        assert rt.guard._turns_without_progress == 0
    finally:
        await runner2._stop_guard(session2.id, "ext-ro")
        await _shutdown(runner2, keeper2)


async def test_concurrent_guard_trip_survives_exception_in_run_tool_loop(tmp_path: Path) -> None:
    folder = tmp_path / "race_proj"
    folder.mkdir()
    runner, keeper, session, _, _ = await _make_local_env(
        tmp_path, [_text_turn("never")], workspace=folder
    )
    try:
        async def trip_then_raise(*args: Any, **kwargs: Any) -> Any:
            run_id = runner._runtimes[session.id].active_run_id
            assert run_id is not None
            await runner.trip_guard(
                session.id,
                run_id,
                guards.Guard(kind="stall", count=180, seconds=180, at="2026-12-26T00:00:00Z", saved=False),
                cancel_run=False,
            )
            raise RuntimeError("boom during guard stop")

        runner._prepare_local_step = trip_then_raise  # type: ignore[method-assign]
        await runner.handle_user_message(session.id, "race")
        ended = await _wait_done(runner, session.id)
        work = _work_of(runner, keeper, ended)
        assert ended.last_run is not None and ended.last_run.outcome == "stopped"
        assert work.why == "guard"
        assert work.guard is not None and work.guard.kind == "stall"
    finally:
        await _shutdown(runner, keeper)


class _FakeAsked:
    def __init__(self, ids: list[str] | None = None) -> None:
        self._ids = list(ids or [])

    async def ask(self, session_id: str, name: str, why: str, who: str | None) -> str:
        return "Saved."

    def cancel_for_session(self, session_id: str, reason: str = "") -> list[str]:
        ids, self._ids = self._ids, []
        return ids

    async def stop(self, session_id: str) -> None:
        return None


def test_codex_diff_blank_lines_still_block_emptying(tmp_path: Path) -> None:
    folder = tmp_path / "blank_diffs"
    folder.mkdir()
    router = folder / "router.ts"
    router.write_text(LARGE_LINES, encoding="utf-8")
    lines = LARGE_LINES.splitlines()

    diff_eof = f"@@ -1,{len(lines)} +0,0 @@\n" + "".join(f"-{line}\n" for line in lines) + "\n"
    hit_eof = agent_turn.check_pre_write_diff(str(folder), "router.ts", diff_eof)
    assert hit_eof is not None and hit_eof[0].kind == "file_emptied" and hit_eof[0].before is True

    first, second = lines[:110], lines[110:]
    diff_double = (
        f"@@ -1,{len(first)} +0,0 @@\n"
        + "".join(f"-{line}\n" for line in first)
        + "\n\n"
        + f"@@ -{len(first) + 1},{len(second)} +0,0 @@\n"
        + "".join(f"-{line}\n" for line in second)
        + "\n"
    )
    hit_double = agent_turn.check_pre_write_diff(str(folder), "router.ts", diff_double)
    assert hit_double is not None and hit_double[0].kind == "file_emptied" and hit_double[0].before is True

    diff_garbage = diff_eof + "not a hunk\n"
    assert agent_turn.check_pre_write_diff(str(folder), "router.ts", diff_garbage) is None


def test_large_files_over_4mb_detect_pre_write_and_post_step(tmp_path: Path) -> None:
    size = 5 * 1024 * 1024
    big = tmp_path / "big.bin"
    with big.open("wb") as handle:
        handle.truncate(size)

    hit_edit = agent_turn.check_pre_write_edit(
        str(tmp_path), "big.bin", [("a" * size, "", False)]
    )
    assert hit_edit is not None and hit_edit[0].kind == "file_emptied" and hit_edit[0].before is True
    assert (
        agent_turn.check_pre_write_edit(str(tmp_path), "big.bin", [("a" * 10, "b" * 5, False)])
        is None
    )

    hit_diff = agent_turn.check_pre_write_diff(
        str(tmp_path), "big.bin", f"@@ -1,1 +0,0 @@\n-{'a' * size}\n"
    )
    assert hit_diff is not None and hit_diff[0].kind == "file_emptied" and hit_diff[0].before is True

    hit_dash_diff = agent_turn.check_pre_write_diff(
        str(tmp_path), "big.bin", f"@@ -1,1 +0,0 @@\n--- {'a' * size}\n"
    )
    assert (
        hit_dash_diff is not None
        and hit_dash_diff[0].kind == "file_emptied"
        and hit_dash_diff[0].before is True
    )

    huge = tmp_path / "huge.bin"
    with huge.open("wb") as handle:
        handle.truncate(int(4.5 * 1024 * 1024))
    baseline = {"huge.bin": agent_turn.FileEntry(size=100 * 1024 * 1024, mtime_ns=0, lines=0)}
    hit_post = agent_turn.check_post_step_baseline(
        str(tmp_path), baseline, settings=GuardSettings()
    )
    assert (
        hit_post is not None
        and hit_post.kind == "file_emptied"
        and hit_post.before is False
        and hit_post.file == "huge.bin"
    )


def test_scan_file_baseline_counts_small_multiline_after_large_files(tmp_path: Path) -> None:
    folder = tmp_path / "many_large"
    folder.mkdir()
    for idx in range(16):
        blob = folder / f"a_{idx:02d}.bin"
        with blob.open("wb") as handle:
            handle.truncate(1024 * 1024)
    router = folder / "router.ts"
    router.write_text("x = 1\n" * 220, encoding="utf-8")

    baseline = agent_turn.scan_file_baseline(str(folder), GuardSettings())
    assert "router.ts" in baseline
    assert baseline["router.ts"].lines == 220
    assert all(f"a_{idx:02d}.bin" in baseline for idx in range(16))

    router.write_text("", encoding="utf-8")
    hit = agent_turn.check_post_step_baseline(str(folder), baseline, settings=GuardSettings())
    assert hit is not None and hit.kind == "file_emptied" and hit.file == "router.ts" and hit.before is False


async def test_concurrent_same_agent_sessions_do_not_trip_shared_quota(tmp_path: Path) -> None:
    folder_a = tmp_path / "proj_a"
    folder_b = tmp_path / "proj_b"
    folder_a.mkdir()
    folder_b.mkdir()
    runner, keeper, _, _, _ = await _make_local_env(tmp_path, [_text_turn("ok")], workspace=folder_a)
    try:
        session_a = await runner.db.create_session(
            title="A", workspace_path=str(folder_a), agent_id="claude", agent_mode="agent", model_id="default"
        )
        session_b = await runner.db.create_session(
            title="B", workspace_path=str(folder_b), agent_id="claude", agent_mode="agent", model_id="default"
        )
        known = runner.agents._known["claude"]
        known.info.usage = [AgentUsage(name="5 hours", used=0.20)]
        await runner._start_guard(session_a, "run-a")
        await runner._start_guard(session_b, "run-b")

        known.info.usage = [AgentUsage(name="5 hours", used=0.26)]
        assert await runner.record_guard_turn(session_a.id, "run-a", session=session_a) is None

        # Even if B finishes before A's next turn, the dirty flag refreshes A's baseline once.
        await runner._stop_guard(session_b.id, "run-b")
        known.info.usage = [AgentUsage(name="5 hours", used=0.32)]
        assert await runner.record_guard_turn(session_a.id, "run-a", session=session_a) is None

        # Once A runs alone again, its own jump trips no_progress.
        known.info.usage = [AgentUsage(name="5 hours", used=0.38)]
        tripped = await runner.record_guard_turn(session_a.id, "run-a", session=session_a)
        assert tripped is not None and tripped.kind == "no_progress"
    finally:
        await runner._stop_guard(session_a.id, "run-a")
        await runner._stop_guard(session_b.id, "run-b")
        await _shutdown(runner, keeper)


@pytest.mark.parametrize(
    ("agent_id", "prompt", "agent_mode", "sandbox_policy"),
    [
        ("claude", "claude_write_empty", "ask", "workspace"),
        ("claude", "claude_write_empty", "plan", "workspace"),
        ("claude", "claude_write_empty", "agent", "read_only"),
        ("codex", "codex_diff_empty", "ask", "workspace"),
        ("codex", "codex_diff_empty", "agent", "read_only"),
        ("antigravity", "acp_write_empty", "ask", "workspace"),
        ("antigravity", "acp_write_empty", "agent", "read_only"),
    ],
)
async def test_external_readonly_sessions_do_not_trip_file_emptied(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    agent_id: str,
    prompt: str,
    agent_mode: str,
    sandbox_policy: str,
) -> None:
    folder = tmp_path / f"ro_{agent_id}_{agent_mode}_{sandbox_policy}"
    folder.mkdir()
    router = folder / "router.ts"
    router.write_text(LARGE_LINES, encoding="utf-8")
    runner, keeper, session, _, _, notes_file = await _make_external_env(
        tmp_path, monkeypatch, agent_id, agent_mode=agent_mode, workspace=folder
    )
    try:
        if sandbox_policy != "workspace":
            await runner.db.update_session(session.id, sandbox_policy=sandbox_policy)
        await runner.handle_user_message(session.id, prompt)
        ended = await _wait_done(runner, session.id)
        work = _work_of(runner, keeper, ended)
        assert router.read_text(encoding="utf-8") == LARGE_LINES
        expected_outcome = "completed" if agent_id == "claude" else "empty"
        assert ended.last_run is not None and ended.last_run.outcome == expected_outcome
        assert work.why != "guard"
        assert work.guard is None
        answers = [row["answer"] for row in _read_notes(notes_file) if "answer" in row]
        assert answers
        if agent_id == "claude":
            assert answers[0]["behavior"] == "deny"
        elif agent_id == "codex":
            assert answers[0]["decision"] == "decline"
        else:
            assert answers[0]["outcome"]["optionId"] == "no"
    finally:
        await _shutdown(runner, keeper)


async def test_local_ask_user_and_ask_for_key_skip_no_progress(tmp_path: Path) -> None:
    ask_turns = [
        _tool_turn("ask_user", {"question": f"Choice {i}?", "options": ["A", "B"]})
        for i in range(3)
    ] + [_text_turn("done")]
    runner, keeper, session, listener, _ = await _make_local_env(tmp_path, ask_turns)
    try:
        runner.guard_settings_provider = lambda: GuardSettings(no_progress_turns=3)
        await runner.handle_user_message(session.id, "clarify")
        answered: set[str] = set()
        for _ in range(3):
            asked = await _wait_until(
                lambda: next(
                    (
                        e
                        for e in listener.events
                        if e["type"] == "question_required" and e["question"]["id"] not in answered
                    ),
                    None,
                ),
                "question",
            )
            qid = asked["question"]["id"]
            answered.add(qid)
            await runner.resolve_question(qid, "A")
        ended = await _wait_done(runner, session.id)
        assert ended.last_run is not None and ended.last_run.outcome == "completed"
        assert _work_of(runner, keeper, ended).why != "guard"
    finally:
        await _shutdown(runner, keeper)

    key_turns = [
        _tool_turn("ask_for_key", {"name": f"API_KEY_{i}", "why": "needed"})
        for i in range(3)
    ] + [_text_turn("done")]
    runner2, keeper2, session2, _, _ = await _make_local_env(tmp_path, key_turns)
    try:
        runner2.asked = _FakeAsked()  # type: ignore[assignment]
        runner2.guard_settings_provider = lambda: GuardSettings(no_progress_turns=3)
        await runner2.handle_user_message(session2.id, "keys")
        ended2 = await _wait_done(runner2, session2.id)
        assert ended2.last_run is not None and ended2.last_run.outcome == "completed"
        assert _work_of(runner2, keeper2, ended2).why != "guard"
    finally:
        await _shutdown(runner2, keeper2)


async def test_trip_guard_emits_secret_and_steer_cancelled_and_clears_pins(tmp_path: Path) -> None:
    runner, keeper, session, listener, _ = await _make_local_env(tmp_path, [_text_turn("ok")])
    try:
        runner.asked = _FakeAsked(["sec-1"])  # type: ignore[assignment]
        await runner.db.begin_run(session.id, "2026-12-26T00:00:00Z")
        rt = runner._rt(session.id)
        rt.active_run_id = "run-g"
        rt.steer_queue = [
            QueuedSteer(
                id="st-1",
                content="follow up",
                mode="queue",
                created_at="2026-12-26T00:00:00Z",
            )
        ]
        rt.steer_pins = {"st-1": [PreviewPin(id="p1", label="button")]}

        guard = guards.Guard(
            kind="stall", count=180, seconds=180, at="2026-12-26T00:00:00Z", saved=False
        )
        assert await runner.trip_guard(session.id, "run-g", guard, cancel_run=False)
        assert rt.steer_queue == []
        assert rt.steer_pins == {}

        await runner._finalize_guard_stop(session.id, "run-g", session)
        assert {"type": "secret_cancelled", "id": "sec-1"} in listener.events
        assert {"type": "steer_cancelled", "steer_id": "st-1"} in listener.events
        assert rt.guard_cancelled_secrets == []
        assert rt.guard_cancelled_steers == []
    finally:
        await _shutdown(runner, keeper)


def test_redirection_distinguishes_saved_and_unsaved_work(tmp_path: Path) -> None:
    from hypergravity_server.stakes.serious import serious

    file = tmp_path / "router.ts"
    file.write_text(LARGE_LINES)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "router.ts"], cwd=tmp_path, check=True)
    assert not serious(": > router.ts", str(tmp_path))
    file.write_text(LARGE_LINES + "unsaved\n")
    assert serious(": > router.ts", str(tmp_path))
