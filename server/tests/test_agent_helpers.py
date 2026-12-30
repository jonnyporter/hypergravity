"""Visible sub-agents for Claude Code and Codex, including isolation, approvals, and stop."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from support.programs import script_program
from test_agents import Desk

from hypergravity_server.agent import (
    AgentRunner,
    ApprovalManager,
    QuestionManager,
    SessionBroadcaster,
)
from hypergravity_server.agents import catalog, claude_code
from hypergravity_server.agents.claude_code import ClaudeCode
from hypergravity_server.agents.codex import Codex
from hypergravity_server.agents.turn import AgentTurn
from hypergravity_server.db import Database, utc_now
from hypergravity_server.lmstudio import LMStudioClient
from hypergravity_server.models import ChatMessage, ToolCallItem
from hypergravity_server.platform import is_process_alive

_CLAUDE_SUBAGENT_SCRIPT = r"""
import json
import os
import time
import subprocess
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
NOTES = HERE / "notes.jsonl"


def note(**what):
    with NOTES.open("a") as file:
        file.write(json.dumps(what) + "\n")


def out(message):
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def ask_permission(server, name, given, id):
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "ask_person",
            "arguments": {"tool_name": name, "input": given, "tool_use_id": id},
        },
    }
    request = urllib.request.Request(
        server["url"],
        json.dumps(body).encode(),
        {"Content-Type": "application/json", **server["headers"]},
    )
    with urllib.request.urlopen(request, timeout=60) as reply:
        for raw in reply:
            if raw.startswith(b"data: "):
                return json.loads(json.loads(raw[6:])["result"]["content"][0]["text"])
    raise SystemExit("no answer")


def main():
    if sys.argv[1:] == ["--version"]:
        print("9.9.9 (Claude Code)")
        return
    if sys.argv[-1] == "--help":
        print("Usage: claude [options]")
        for opt in (
            "--input-format", "--output-format", "--include-partial-messages", "--verbose",
            "--permission-mode", "--mcp-config", "--settings", "--effort",
            "--disallowedTools", "--model", "--resume",
        ):
            print(f"  {opt}")
        return
    if sys.argv[1:3] == ["auth", "status"]:
        print(json.dumps({"loggedIn": True, "subscriptionType": "max"}))
        return
    args = sys.argv[1:]
    if "--mcp-config" not in args:
        for raw in sys.stdin:
            msg = json.loads(raw)
            if msg.get("type") == "control_request":
                out({
                    "type": "control_response",
                    "response": {
                        "subtype": "success",
                        "request_id": msg.get("request_id"),
                        "response": {"models": [{"value": "default", "displayName": "Default"}]},
                    },
                })
        return
    note(args=args)
    config = json.loads(Path(args[args.index("--mcp-config") + 1]).read_text())
    server = config["mcpServers"]["hypergravity"]
    for raw in sys.stdin:
        msg = json.loads(raw)
        if msg.get("type") == "control_request":
            assert msg["request"]["subtype"] == "initialize"
            out({"type": "control_response", "response": {"subtype": "success", "request_id": msg["request_id"], "response": {}}})
            continue
        word = msg["message"]["content"][0]["text"].rsplit("\n", 1)[-1]
        out({"type": "system", "subtype": "init", "session_id": "claude-sub-1"})
        helper_in = {"description": "Edit via child", "subagent_type": "Coder", "prompt": word}
        out({
            "type": "assistant",
            "parent_tool_use_id": None,
            "message": {"id": "p_msg", "content": [{"type": "tool_use", "id": "p1", "name": "Task", "input": helper_in}]},
        })
        if word == "stop":
            child_proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
            (HERE / "child.pid").write_text(str(child_proc.pid))
            out({
                "type": "assistant",
                "parent_tool_use_id": "p1",
                "message": {"id": "c_msg", "content": [{"type": "tool_use", "id": "c1", "name": "Bash", "input": {"command": "sleep 60"}}]},
            })
            time.sleep(60)
        if word in ("write", "plan", "ask", "read_only"):
            out({
                "type": "assistant",
                "parent_tool_use_id": "p1",
                "message": {"id": "c_txt", "content": [{"type": "text", "text": "CHILD PROSE"}]},
            })
            out({
                "type": "assistant",
                "parent_tool_use_id": "p1",
                "message": {"id": "c_plan", "content": [{"type": "tool_use", "id": "cp1", "name": "TodoWrite", "input": {"todos": [{"content": "Child todo", "status": "pending"}]}}]},
            })
            target = str(Path(os.getcwd(), "child.txt"))
            given = {"file_path": target, "content": "from child\n"}
            out({
                "type": "assistant",
                "parent_tool_use_id": "p1",
                "message": {"id": "c_msg", "content": [{"type": "tool_use", "id": "c1", "name": "Write", "input": given}]},
            })
            answer = ask_permission(server, "Write", given, "c1")
            note(child_answer=answer)
            if answer["behavior"] == "allow":
                Path(target).write_text("from child\n")
                out({
                    "type": "user",
                    "parent_tool_use_id": "p1",
                    "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1", "content": "Created"}]},
                })
            else:
                out({
                    "type": "user",
                    "parent_tool_use_id": "p1",
                    "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1", "content": "Denied", "is_error": True}]},
                })
        out({
            "type": "user",
            "parent_tool_use_id": None,
            "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "p1", "content": "Helper finished"}]},
        })
        out({"type": "assistant", "parent_tool_use_id": None, "message": {"id": "end", "content": [{"type": "text", "text": "Parent done."}]}})
        out({"type": "result", "is_error": False, "session_id": "claude-sub-1", "result": "Done."})


main()
"""

_CODEX_SUBAGENT_SCRIPT = r"""
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
NOTES = HERE / "notes.jsonl"


def note(**what):
    with NOTES.open("a") as file:
        file.write(json.dumps(what) + "\n")


def out(message):
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


class Line:
    def __init__(self, handle):
        self.handle = handle
        self.replies = {}
        self.arrived = threading.Condition()
        self.stopped = threading.Event()

    def tell(self, method, **params):
        out({"method": method, "params": params})

    def ask(self, method, **params):
        id = f"q{len(self.replies)}"
        out({"id": id, "method": method, "params": params})
        with self.arrived:
            self.arrived.wait_for(lambda: id in self.replies, 60)
        return self.replies[id]

    def run(self):
        for raw in sys.stdin:
            msg = json.loads(raw)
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
        out({"id": msg["id"], "result": ans})


def main():
    if sys.argv[1:] == ["--version"]:
        print("codex-cli 9.9.9")
        return
    thread = "codex-parent"
    child_thread = "codex-child-1"

    def run_turn(line, word):
        line.tell(
            "item/started",
            threadId=thread,
            turnId="turn-1",
            item={
                "type": "collabAgentToolCall",
                "id": "h1",
                "tool": "spawnAgent",
                "prompt": "Run child work",
                "model": "gpt-6-luna",
                "receiverThreadIds": [child_thread],
                "status": "inProgress",
            },
        )
        if word == "stop":
            proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
            (HERE / "child.pid").write_text(str(proc.pid))
            line.tell(
                "item/started",
                threadId=child_thread,
                turnId="turn-1",
                item={
                    "type": "commandExecution",
                    "id": "cc1",
                    "command": "sleep 60",
                    "commandActions": [{"type": "unknown", "command": "sleep 60"}],
                    "status": "inProgress",
                },
            )
            line.stopped.wait(60)
            line.tell("turn/completed", threadId=thread, turn={"id": "turn-1", "status": "interrupted"})
            return

        line.tell("item/agentMessage/delta", threadId=child_thread, itemId="ca1", delta="CHILD PROSE")
        line.tell("item/reasoning/summaryTextDelta", threadId=child_thread, itemId="cr1", delta="CHILD THOUGHT")
        line.tell("turn/plan/updated", threadId=child_thread, plan=[{"step": "Child plan", "status": "inProgress"}])
        cmd = {
            "type": "commandExecution",
            "id": "cc1",
            "command": "/bin/zsh -lc 'echo child'",
            "commandActions": [{"type": "unknown", "command": "echo child"}],
        }
        line.tell("item/started", threadId=child_thread, turnId="child-turn", item={**cmd, "status": "inProgress"})
        if word in ("write", "plan", "ask", "read_only"):
            if word == "read_only":
                fc_path = str(Path(os.getcwd(), "child-ro.txt"))
                line.tell(
                    "item/started",
                    threadId=child_thread,
                    turnId="child-turn",
                    item={
                        "type": "fileChange",
                        "id": "fc_ro",
                        "changes": [{"path": fc_path, "kind": {"type": "add"}, "diff": "ro\n"}],
                        "status": "inProgress",
                    },
                )
                ans = line.ask(
                    "item/fileChange/requestApproval",
                    threadId=child_thread,
                    turnId="child-turn",
                    itemId="fc_ro",
                    reason="Write child file",
                )
                note(child_decision=ans)
                status = "completed" if ans.get("decision") == "accept" else "declined"
                line.tell(
                    "item/completed",
                    threadId=child_thread,
                    turnId="child-turn",
                    item={
                        "type": "fileChange",
                        "id": "fc_ro",
                        "changes": [{"path": fc_path, "kind": {"type": "add"}, "diff": "ro\n"}],
                        "status": status,
                    },
                )
            else:
                ans = line.ask(
                    "item/commandExecution/requestApproval",
                    threadId=child_thread,
                    turnId="child-turn",
                    itemId="cc1",
                    command="/bin/zsh -lc 'echo child'",
                    reason="Run child check",
                )
                note(child_decision=ans)
                if ans.get("decision") == "accept":
                    line.tell("item/commandExecution/outputDelta", threadId=child_thread, itemId="cc1", delta="child\n")
                    line.tell("item/completed", threadId=child_thread, turnId="child-turn", item={**cmd, "status": "completed", "exitCode": 0, "aggregatedOutput": "child\n"})
                else:
                    line.tell("item/completed", threadId=child_thread, turnId="child-turn", item={**cmd, "status": "declined"})
        # Child completion matches parent turn id and must not complete the parent turn.
        line.tell("turn/completed", threadId=child_thread, turn={"id": "turn-1", "status": "completed"})
        line.tell(
            "item/completed",
            threadId=thread,
            turnId="turn-1",
            item={
                "type": "collabAgentToolCall",
                "id": "h1",
                "tool": "spawnAgent",
                "prompt": "Run child work",
                "model": "gpt-6-luna",
                "receiverThreadIds": [child_thread],
                "status": "completed",
            },
        )
        line.tell("item/agentMessage/delta", threadId=thread, itemId="a1", delta="Parent done.")
        line.tell("turn/completed", threadId=thread, turn={"id": "turn-1", "status": "completed"})

    def handle(line, method, params):
        if method == "account/read":
            return {"requiresOpenaiAuth": True, "account": {"type": "chatgpt", "planType": "plus"}}
        if method == "model/list":
            return {"data": [{"model": "gpt-6-luna", "displayName": "GPT-6-Luna", "isDefault": True, "hidden": False, "supportedReasoningEfforts": []}]}
        if method == "account/rateLimits/read":
            return {"rateLimits": {}}
        if method in ("thread/start", "thread/resume"):
            return {"thread": {"id": thread}}
        if method == "turn/start":
            note(turn_start=params)
            raw_text = params["input"][0]["text"].split("\n\n(", 1)[0]
            word = raw_text.rsplit("\n", 1)[-1].strip()
            line.stopped.clear()
            threading.Timer(0.05, run_turn, (line, word)).start()
            return {"turn": {"id": "turn-1"}}
        if method == "turn/interrupt":
            line.stopped.set()
        return {}

    Line(handle).run()


main()
"""


def _write_program(path: Path, source: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    script_program(path, f"#!{sys.executable}\n{source}")


async def _wait_gone(pid: int) -> None:
    for _ in range(200):
        if not is_process_alive(pid):
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"Child process {pid} survived parent stop")


@pytest.fixture
async def helper_desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Desk]:
    if not (home := os.environ.get("HOME")) or not Path(home).is_relative_to(tmp_path):
        (tmp_path / "home").mkdir(exist_ok=True)
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    programs = tmp_path / "programs"
    _write_program(programs / "claude", _CLAUDE_SUBAGENT_SCRIPT)
    _write_program(programs / "codex", _CODEX_SUBAGENT_SCRIPT)

    async def path() -> str:
        return str(programs)

    monkeypatch.setattr(catalog, "search_path", path)
    folder = tmp_path / "project"
    folder.mkdir()
    db = Database(tmp_path / "test.db")
    await db.init()
    runner = AgentRunner(
        db=db,
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        broadcaster=SessionBroadcaster(),
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    yield Desk(runner, folder.resolve(), programs / "notes.jsonl")
    await runner.shutdown()


async def test_tool_call_item_backward_compat_and_db_round_trip(tmp_path: Path) -> None:
    legacy = ToolCallItem.model_validate(
        {"id": "t1", "name": "read_file", "arguments_json": '{"path": "a.py"}'}
    )
    assert legacy.parent_call_id is None
    assert legacy.helper_name is None

    db = Database(tmp_path / "test.db")
    await db.init()
    session = await db.create_session(title="S", workspace_path=str(tmp_path), model_id="default")
    child = ToolCallItem(
        id="c1",
        name="read_file",
        arguments_json='{"path": "b.py"}',
        parent_call_id="p1",
        helper_name="Explore",
    )
    await db.add_message(
        ChatMessage(id="m1", session_id=session.id, role="assistant", tool_calls=[child], created_at=utc_now())
    )
    loaded = (await db.list_messages(session.id))[0].tool_calls[0]
    assert loaded.parent_call_id == "p1"
    assert loaded.helper_name == "Explore"


async def test_turn_preserves_parent_metadata_and_tags_output_delta(helper_desk: Desk) -> None:
    session = await helper_desk.session("claude")
    turn = AgentTurn(helper_desk.runner, session, "run-1")
    await turn.step("p0", "run_command", {"command": "echo root"})
    await turn.step_output("p0", "root\n")
    await turn.step("c1", "run_command", {"command": "echo child"}, parent_call_id="h1", helper_name="Scout")
    # A later call without parent metadata (as in Claude permission callbacks) keeps it intact.
    await turn.step("c1", "run_command", {"command": "echo child"})
    await turn.step("self", "run_command", {"command": "noop"}, parent_call_id="self")
    await turn.step_output("c1", "child\n")
    await turn.end_message("completed")

    deltas = [e for e in helper_desk.seen.events if e["type"] == "tool_output_delta"]
    assert "parent_call_id" not in deltas[0]
    assert deltas[1]["tool_call_id"] == "c1"
    assert deltas[1]["parent_call_id"] == "h1"

    tools = {t.id: t for m in await helper_desk.messages(session) for t in m.tool_calls}
    assert tools["c1"].parent_call_id == "h1"
    assert tools["c1"].helper_name == "Scout"
    assert tools["self"].parent_call_id is None


async def test_claude_drafts_isolation_and_suppression(helper_desk: Desk) -> None:
    session = await helper_desk.session("claude")
    turn = AgentTurn(helper_desk.runner, session, "run-claude")
    driver = ClaudeCode("claude", {}, turn, None)

    await driver._take(
        {"type": "stream_event", "parent_tool_use_id": None, "event": {"type": "message_start", "message": {"id": "m1"}}}
    )
    await driver._take(
        {"type": "stream_event", "parent_tool_use_id": None, "event": {"type": "content_block_start", "index": 0, "content_block": {"type": "tool_use", "name": "Write"}}}
    )
    await driver._take(
        {"type": "stream_event", "parent_tool_use_id": None, "event": {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": '{"file_path": "parent.py"'}}}
    )

    # Child stream reuses index 0 and sends message_start; parent draft stays intact.
    await driver._take(
        {"type": "stream_event", "parent_tool_use_id": "p1", "event": {"type": "message_start", "message": {"id": "m_child"}}}
    )
    await driver._take(
        {"type": "stream_event", "parent_tool_use_id": "p1", "event": {"type": "content_block_start", "index": 0, "content_block": {"type": "tool_use", "name": "Bash"}}}
    )
    await driver._take(
        {"type": "stream_event", "parent_tool_use_id": "p1", "event": {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": '{"command": "ls"}'}}}
    )
    await driver._take(
        {"type": "stream_event", "parent_tool_use_id": "p1", "event": {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "hidden stream"}}}
    )
    await driver._take(
        {"type": "stream_event", "parent_tool_use_id": "p1", "event": {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "hidden thought"}}}
    )

    assert driver._drafts[(None, 0)] == ["Write", '{"file_path": "parent.py"']
    assert driver._drafts[("p1", 0)] == ["Bash", '{"command": "ls"}']
    assert "m_child" not in driver._streamed

    await driver._take(
        {"type": "system", "subtype": "init", "session_id": "wrong-ref", "parent_tool_use_id": "p1"}
    )
    await driver._take(
        {"type": "rate_limit_event", "parent_tool_use_id": "p1", "rate_limit_info": {"unifiedWindows": {"five_hour": {"utilization": 0.99, "resetsAt": 1}}}}
    )
    assert driver.ref is None
    assert await driver._take({"type": "result", "parent_tool_use_id": "p1", "is_error": False, "result": "child done"}) is None

    # Parent helper, grandchild helper, child tool call, and suppressed prose/plans.
    await driver._take({
        "type": "assistant",
        "parent_tool_use_id": None,
        "message": {"id": "a1", "content": [{"type": "tool_use", "id": "p1", "name": "Task", "input": {"description": "Outer", "subagent_type": "Explore"}}]},
    })
    await driver._take({
        "type": "assistant",
        "parent_tool_use_id": "p1",
        "message": {"id": "a2", "content": [
            {"type": "text", "text": "secret child text"},
            {"type": "thinking", "thinking": "secret child thought"},
            {"type": "tool_use", "id": "cp1", "name": "TodoWrite", "input": {"todos": [{"content": "Child task", "status": "pending"}]}},
            {"type": "tool_use", "id": "p2", "name": "Agent", "input": {"name": "Verifier", "description": "Inner"}},
        ]},
    })
    await driver._take({
        "type": "assistant",
        "parent_tool_use_id": "p2",
        "message": {"id": "a3", "content": [{"type": "tool_use", "id": "c2", "name": "Read", "input": {"file_path": "a.py"}}]},
    })
    await driver._take({
        "type": "user",
        "parent_tool_use_id": "p1",
        "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "p1", "content": "mismatch"}]},
    })
    await driver._take({
        "type": "user",
        "parent_tool_use_id": "p2",
        "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c2", "content": "contents"}]},
    })
    assert await driver._decide("ExitPlanMode", {"plan": "child plan"}, "p2") == {
        "behavior": "deny",
        "message": "The person reads the plan now and will say how to go on. Stop here.",
    }
    await turn.settle("completed")

    assert not any(e["type"] in ("content_delta", "reasoning_delta", "plan_updated") for e in helper_desk.seen.events)
    tools = {t.id: t for m in await helper_desk.messages(session) for t in m.tool_calls}
    assert tools["p1"].parent_call_id is None and tools["p1"].helper_name == "Explore"
    assert tools["p2"].parent_call_id == "p1" and tools["p2"].helper_name == "Verifier"
    assert tools["c2"].parent_call_id == "p2" and tools["c2"].helper_name == "Verifier"
    assert tools["c2"].status == "completed" and tools["c2"].output == "contents"
    assert tools["p1"].status == "rejected"


@pytest.mark.parametrize("decision", ["approve", "reject"])
async def test_claude_child_approval_and_modes(helper_desk: Desk, decision: str) -> None:
    session = await helper_desk.session("claude")
    await helper_desk.runner.handle_user_message(session.id, "write")
    asked = (await helper_desk.until(lambda: helper_desk.event("approval_required"), "child approval"))["approval"]
    assert asked["tool_call_id"] == "c1"
    assert asked["tool_name"] == "write_file"
    await helper_desk.runner.resolve_approval(asked["id"], decision)
    assert await helper_desk.done(session) == "completed"
    assert (helper_desk.folder / "child.txt").exists() is (decision == "approve")

    assert not any(e["type"] == "plan_updated" for e in helper_desk.seen.events)
    content = "".join(e["delta"] for e in helper_desk.seen.events if e["type"] == "content_delta")
    assert "CHILD PROSE" not in content and "Parent done." in content
    tools = {t.id: t for m in await helper_desk.messages(session) for t in m.tool_calls}
    assert tools["c1"].parent_call_id == "p1"
    assert tools["c1"].helper_name == "Coder"
    assert tools["c1"].status == ("completed" if decision == "approve" else "rejected")

    (helper_desk.folder / "child.txt").unlink(missing_ok=True)
    helper_desk.seen.events.clear()
    plan_session = await helper_desk.session("claude", agent_mode="plan")
    assert await helper_desk.says(plan_session, "plan") == "completed"
    assert helper_desk.event("approval_required") is None
    assert not (helper_desk.folder / "child.txt").exists()
    plan_tools = {t.id: t for m in await helper_desk.messages(plan_session) for t in m.tool_calls}
    assert plan_tools["c1"].parent_call_id == "p1"
    assert plan_tools["c1"].status == "rejected"
    assert "Blocked:" in (plan_tools["c1"].output or "")
    plan_args = helper_desk.notes("args")[-1]
    assert plan_args[plan_args.index("--permission-mode") + 1] == "plan"

    helper_desk.seen.events.clear()
    ask_session = await helper_desk.session("claude", agent_mode="ask")
    assert await helper_desk.says(ask_session, "ask") == "completed"
    assert helper_desk.event("approval_required") is None
    assert not (helper_desk.folder / "child.txt").exists()
    ask_tools = {t.id: t for m in await helper_desk.messages(ask_session) for t in m.tool_calls}
    assert ask_tools["c1"].parent_call_id == "p1"
    assert ask_tools["c1"].status == "rejected"
    assert "Blocked:" in (ask_tools["c1"].output or "")
    ask_args = helper_desk.notes("args")[-1]
    ask_disallowed = set(ask_args[ask_args.index("--disallowedTools") + 1].split(","))
    assert {"Edit", "Write", "MultiEdit", "NotebookEdit", "Bash"} <= ask_disallowed

    helper_desk.seen.events.clear()
    ro_session = await helper_desk.session("claude", sandbox_policy="read_only")
    assert await helper_desk.says(ro_session, "read_only") == "completed"
    assert helper_desk.event("approval_required") is None
    assert not (helper_desk.folder / "child.txt").exists()
    ro_tools = {t.id: t for m in await helper_desk.messages(ro_session) for t in m.tool_calls}
    assert ro_tools["c1"].parent_call_id == "p1"
    assert ro_tools["c1"].status == "rejected"
    assert "Blocked:" in (ro_tools["c1"].output or "")
    ro_args = helper_desk.notes("args")[-1]
    ro_disallowed = set(ro_args[ro_args.index("--disallowedTools") + 1].split(","))
    assert {"Edit", "Write", "MultiEdit", "NotebookEdit"} <= ro_disallowed


async def test_claude_stop_kills_process_group_and_settles_child(helper_desk: Desk) -> None:
    session = await helper_desk.session("claude")
    await helper_desk.runner.handle_user_message(session.id, "stop")
    await helper_desk.until(
        lambda: any(
            e["type"] == "tool_call_started" and e["tool_call"]["id"] == "c1"
            for e in helper_desk.seen.events
        ),
        "child step started",
    )
    pid = int((helper_desk.notes_file.parent / "child.pid").read_text())
    await helper_desk.runner.stop(session.id)
    assert await helper_desk.done(session) == "stopped"
    await _wait_gone(pid)

    tools = {t.id: t for m in await helper_desk.messages(session) for t in m.tool_calls}
    assert tools["p1"].status == "rejected"
    assert tools["c1"].parent_call_id == "p1"
    assert tools["c1"].status == "rejected"
    assert "Cancelled" in (tools["c1"].output or "")


async def test_codex_child_mapping_suppression_and_isolation(helper_desk: Desk) -> None:
    session = await helper_desk.session("codex")
    turn = AgentTurn(helper_desk.runner, session, "run-codex")
    driver = Codex("codex", {}, turn, None)
    driver.ref = "parent-thread"
    driver._done = asyncio.get_running_loop().create_future()
    driver._turn_id = None

    await driver._notice("item/started", {
        "threadId": "parent-thread",
        "item": {"type": "commandExecution", "id": "root-cmd", "command": "echo hi", "status": "inProgress"},
    })
    await driver._notice("item/started", {
        "threadId": "parent-thread",
        "item": {
            "type": "collabAgentToolCall",
            "id": "h1",
            "tool": "spawnAgent",
            "prompt": "Check files",
            "agentType": "explorer",
            "receiverThreadIds": ["child-1"],
            "status": "inProgress",
        },
    })
    # Subsequent wait/sendInput referencing the same thread must not steal ownership from h1.
    await driver._notice("item/started", {
        "threadId": "parent-thread",
        "item": {
            "type": "collabAgentToolCall",
            "id": "h_wait",
            "tool": "wait",
            "prompt": "Wait for child",
            "receiverThreadIds": ["child-1"],
            "status": "inProgress",
        },
    })
    assert driver._child_parents["child-1"] == "h1"

    # Child prose, thoughts, plans, rate limits, errors, and turn/completed stay suppressed.
    await driver._notice("item/agentMessage/delta", {"threadId": "child-1", "itemId": "ca", "delta": "NO"})
    await driver._notice("item/reasoning/summaryTextDelta", {"threadId": "child-1", "itemId": "cr", "delta": "NO"})
    await driver._notice("item/reasoning/textDelta", {"threadId": "child-1", "itemId": "cr", "delta": "NO"})
    await driver._notice("item/reasoning/summaryPartAdded", {"threadId": "child-1", "itemId": "cr"})
    await driver._notice("turn/plan/updated", {"threadId": "child-1", "plan": [{"step": "NO", "status": "inProgress"}]})
    await driver._notice("item/completed", {"threadId": "child-1", "item": {"type": "agentMessage", "id": "ca", "text": "NO"}})
    await driver._notice("item/completed", {"threadId": "child-1", "item": {"type": "reasoning", "id": "cr", "summary": ["NO"]}})
    await driver._notice("item/completed", {"threadId": "child-1", "item": {"type": "plan", "id": "cp", "text": "NO"}})
    await driver._notice("account/rateLimits/updated", {"threadId": "child-1", "rateLimits": {"primary": {"usedPercent": 99, "windowDurationMins": 60}}})
    await driver._notice("error", {"threadId": "child-1", "willRetry": True})
    await driver._notice("turn/completed", {"threadId": "child-1", "turn": {"id": "turn-1", "status": "completed"}})
    assert not driver._done.done()
    assert driver._ended == {}

    # Child cannot close or ask approvals for a parent item ID.
    await driver._notice("item/completed", {"threadId": "child-1", "item": {"type": "commandExecution", "id": "root-cmd", "command": "echo hi", "status": "completed", "exitCode": 0}})
    assert await driver._answer("item/commandExecution/requestApproval", {"threadId": "child-1", "itemId": "root-cmd", "command": "echo bad"}) == {"decision": "decline"}
    assert await driver._answer("item/commandExecution/requestApproval", {"threadId": "unknown-thread", "itemId": "u1", "command": "echo nope"}) == {"decision": "decline"}
    assert await driver._answer("item/tool/requestUserInput", {"threadId": "unknown-thread", "itemId": "u2", "questions": []}) == {"answers": {}}

    # Child tool call, outputDelta, multi-file change, and grandchild thread preserve parent_call_id.
    await driver._notice("item/started", {
        "threadId": "child-1",
        "item": {"type": "commandExecution", "id": "c1", "command": "echo one", "status": "inProgress"},
    })
    await driver._notice("item/commandExecution/outputDelta", {"threadId": "child-1", "itemId": "c1", "delta": "one\n"})
    await driver._notice("item/completed", {
        "threadId": "child-1",
        "item": {"type": "commandExecution", "id": "c1", "command": "echo one", "status": "completed", "exitCode": 0, "aggregatedOutput": "one\n"},
    })
    await driver._notice("item/started", {
        "threadId": "child-1",
        "item": {
            "type": "fileChange",
            "id": "fc1",
            "changes": [
                {"path": str(helper_desk.folder / "a.txt"), "kind": {"type": "add"}, "diff": "a\n"},
                {"path": str(helper_desk.folder / "b.txt"), "kind": {"type": "add"}, "diff": "b\n"},
            ],
        },
    })
    await driver._notice("item/started", {
        "threadId": "child-1",
        "item": {
            "type": "collabAgentToolCall",
            "id": "h2",
            "tool": "spawnAgent",
            "prompt": "Grandchild",
            "nickname": "Checker",
            "receiverThreadIds": ["child-2"],
            "status": "inProgress",
        },
    })
    await driver._notice("item/started", {
        "threadId": "child-2",
        "item": {"type": "webSearch", "id": "w1", "query": "docs", "status": "inProgress"},
    })
    await turn.settle("completed")

    assert not any(e["type"] in ("content_delta", "reasoning_delta", "plan_updated") for e in helper_desk.seen.events)
    deltas = [e for e in helper_desk.seen.events if e["type"] == "tool_output_delta"]
    assert len(deltas) == 1 and deltas[0]["tool_call_id"] == "c1" and deltas[0]["parent_call_id"] == "h1"

    tools = {t.id: t for m in await helper_desk.messages(session) for t in m.tool_calls}
    assert tools["root-cmd"].parent_call_id is None and tools["root-cmd"].status == "rejected"
    assert tools["c1"].parent_call_id == "h1" and tools["c1"].helper_name == "explorer" and tools["c1"].status == "completed"
    assert tools["fc1"].parent_call_id == "h1" and tools["fc1_1"].parent_call_id == "h1"
    assert tools["h2"].parent_call_id == "h1" and tools["h2"].helper_name == "Checker"
    assert tools["w1"].parent_call_id == "h2" and tools["w1"].helper_name == "Checker"


@pytest.mark.parametrize("decision", ["approve", "reject"])
async def test_codex_child_approval_and_modes(helper_desk: Desk, decision: str) -> None:
    session = await helper_desk.session("codex")
    await helper_desk.runner.handle_user_message(session.id, "write")
    asked = (await helper_desk.until(lambda: helper_desk.event("approval_required"), "child approval"))["approval"]
    assert asked["tool_call_id"] == "cc1"
    assert asked["tool_name"] == "run_command"
    await helper_desk.runner.resolve_approval(asked["id"], decision)
    assert await helper_desk.done(session) == "completed"

    assert not any(e["type"] == "plan_updated" for e in helper_desk.seen.events)
    content = "".join(e["delta"] for e in helper_desk.seen.events if e["type"] == "content_delta")
    assert content == "Parent done."
    reasoning = "".join(e["delta"] for e in helper_desk.seen.events if e["type"] == "reasoning_delta")
    assert reasoning == ""
    tools = {t.id: t for m in await helper_desk.messages(session) for t in m.tool_calls}
    assert tools["h1"].helper_name == "gpt-6-luna"
    assert tools["cc1"].parent_call_id == "h1"
    assert tools["cc1"].helper_name == "gpt-6-luna"
    assert tools["cc1"].status == ("completed" if decision == "approve" else "rejected")

    before_decisions = len(helper_desk.notes("child_decision"))
    helper_desk.seen.events.clear()
    plan_session = await helper_desk.session("codex", agent_mode="plan")
    assert await helper_desk.says(plan_session, "plan") == "completed"
    assert helper_desk.event("approval_required") is None
    decisions = helper_desk.notes("child_decision")
    assert len(decisions) == before_decisions + 1
    assert decisions[-1] == {"decision": "decline"}
    plan_tools = {t.id: t for m in await helper_desk.messages(plan_session) for t in m.tool_calls}
    assert plan_tools["cc1"].parent_call_id == "h1"
    assert plan_tools["cc1"].status == "rejected"
    assert "Blocked:" in (plan_tools["cc1"].output or "")
    plan_start = helper_desk.notes("turn_start")[-1]
    assert plan_start["approvalPolicy"] == "never"
    assert plan_start["sandboxPolicy"] == {"type": "readOnly"}

    before_decisions = len(helper_desk.notes("child_decision"))
    helper_desk.seen.events.clear()
    ask_session = await helper_desk.session("codex", agent_mode="ask")
    assert await helper_desk.says(ask_session, "ask") == "completed"
    assert helper_desk.event("approval_required") is None
    decisions = helper_desk.notes("child_decision")
    assert len(decisions) == before_decisions + 1 and decisions[-1] == {"decision": "decline"}
    ask_start = helper_desk.notes("turn_start")[-1]
    assert ask_start["approvalPolicy"] == "never"
    assert ask_start["sandboxPolicy"] == {"type": "readOnly"}
    ask_tools = {t.id: t for m in await helper_desk.messages(ask_session) for t in m.tool_calls}
    assert ask_tools["cc1"].parent_call_id == "h1"
    assert ask_tools["cc1"].status == "rejected"
    assert "Blocked:" in (ask_tools["cc1"].output or "")

    before_decisions = len(helper_desk.notes("child_decision"))
    helper_desk.seen.events.clear()
    ro_session = await helper_desk.session("codex", sandbox_policy="read_only")
    assert await helper_desk.says(ro_session, "read_only") == "completed"
    assert helper_desk.event("approval_required") is None
    decisions = helper_desk.notes("child_decision")
    assert len(decisions) == before_decisions + 1 and decisions[-1] == {"decision": "decline"}
    ro_start = helper_desk.notes("turn_start")[-1]
    assert ro_start["approvalPolicy"] == "on-request"
    assert ro_start["sandboxPolicy"] == {"type": "readOnly"}
    ro_tools = {t.id: t for m in await helper_desk.messages(ro_session) for t in m.tool_calls}
    assert ro_tools["fc_ro"].parent_call_id == "h1"
    assert ro_tools["fc_ro"].status == "rejected"
    assert "Blocked:" in (ro_tools["fc_ro"].output or "")


async def test_codex_stop_kills_process_group_and_settles_child(helper_desk: Desk) -> None:
    session = await helper_desk.session("codex")
    await helper_desk.runner.handle_user_message(session.id, "stop")
    await helper_desk.until(
        lambda: any(
            e["type"] == "tool_call_started" and e["tool_call"]["id"] == "cc1"
            for e in helper_desk.seen.events
        ),
        "child command started",
    )
    pid = int((helper_desk.notes_file.parent / "child.pid").read_text())
    await helper_desk.runner.stop(session.id)
    assert await helper_desk.done(session) == "stopped"
    await _wait_gone(pid)

    tools = {t.id: t for m in await helper_desk.messages(session) for t in m.tool_calls}
    assert tools["h1"].status == "rejected"
    assert tools["cc1"].parent_call_id == "h1"
    assert tools["cc1"].status == "rejected"
    assert "Cancelled" in (tools["cc1"].output or "")


async def test_claude_provisional_timeout_collision_and_draft_cleanup(
    helper_desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(claude_code, "_PATIENCE", 0.02)
    session = await helper_desk.session("claude")
    turn = AgentTurn(helper_desk.runner, session, "run-prov")
    driver = ClaudeCode("claude", {}, turn, None)

    await driver._take({
        "type": "assistant",
        "parent_tool_use_id": None,
        "message": {"id": "pm0", "content": [{"type": "tool_use", "id": "p1", "name": "Task", "input": {"description": "Outer", "subagent_type": "Explore"}}]},
    })

    # Draft cleanup on content_block_stop and helper tool_result.
    for parent_id, index, name in ((None, 0, "Write"), ("p1", 0, "Bash"), ("p1", 1, "Edit")):
        await driver._take({
            "type": "stream_event",
            "parent_tool_use_id": parent_id,
            "event": {"type": "content_block_start", "index": index, "content_block": {"type": "tool_use", "name": name}},
        })
        await driver._take({
            "type": "stream_event",
            "parent_tool_use_id": parent_id,
            "event": {"type": "content_block_delta", "index": index, "delta": {"type": "input_json_delta", "partial_json": "{}"}},
        })
    await driver._take({
        "type": "stream_event",
        "parent_tool_use_id": "p1",
        "event": {"type": "content_block_stop", "index": 0},
    })
    assert ("p1", 0) not in driver._drafts
    assert ("p1", 1) in driver._drafts and (None, 0) in driver._drafts

    # Late ExitPlanMode before stdout assistant must not leak plan text into parent prose.
    assert await driver._decide("ExitPlanMode", {"plan": "hidden late plan"}, "e_late") == {
        "behavior": "deny",
        "message": "The person reads the plan now and will say how to go on. Stop here.",
    }
    assert not any(e["type"] == "content_delta" for e in helper_desk.seen.events)

    # Late Write callback backfills parent_call_id and helper_name while pending_approval.
    decide_write = asyncio.create_task(
        driver._decide("Write", {"file_path": "late.txt", "content": "x\n"}, "c_late")
    )
    asked = (await helper_desk.until(lambda: helper_desk.event("approval_required"), "late approval"))["approval"]
    assert asked["tool_call_id"] == "c_late"
    assert "c_late" in driver._provisional
    assert turn.parent_of("c_late") is None

    await driver._take({
        "type": "assistant",
        "parent_tool_use_id": "p1",
        "message": {"id": "cm_late", "content": [{"type": "tool_use", "id": "c_late", "name": "Write", "input": {"file_path": "late.txt", "content": "x\n"}}]},
    })
    assert "c_late" not in driver._provisional
    assert driver._child_parents["c_late"] == "p1"
    assert turn.parent_of("c_late") == "p1"
    backfilled = next(
        e["tool_call"]
        for e in reversed(helper_desk.seen.events)
        if e["type"] == "tool_call_updated" and e["tool_call"]["id"] == "c_late"
    )
    assert backfilled["parent_call_id"] == "p1"
    assert backfilled["helper_name"] == "Explore"
    assert backfilled["status"] == "pending_approval"

    await helper_desk.runner.resolve_approval(asked["id"], "approve")
    assert (await decide_write)["behavior"] == "allow"
    await driver._take({
        "type": "user",
        "parent_tool_use_id": "p1",
        "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c_late", "content": "late ok"}]},
    })

    # Late AskUserQuestion backfills its generated ask_user step when assistant arrives.
    decide_q = asyncio.create_task(
        driver._decide(
            "AskUserQuestion",
            {"questions": [{"question": "Pick one?", "options": [{"label": "A"}]}]},
            "q_late",
        )
    )
    question = (await helper_desk.until(lambda: helper_desk.event("question_required"), "late question"))["question"]
    assert "q_late" in driver._provisional
    assert turn.parent_of(question["tool_call_id"]) is None
    await driver._take({
        "type": "assistant",
        "parent_tool_use_id": "p1",
        "message": {"id": "qm_late", "content": [{"type": "tool_use", "id": "q_late", "name": "AskUserQuestion", "input": {}}]},
    })
    assert turn.parent_of(question["tool_call_id"]) == "p1"
    await helper_desk.runner.resolve_question(question["id"], "A")
    assert (await decide_q)["behavior"] == "allow"

    # Provisional step claimed by parent cannot later be hijacked by a child.
    helper_desk.seen.events.clear()
    decide_root = asyncio.create_task(
        driver._decide("Write", {"file_path": "root_late.txt", "content": "r\n"}, "r_late")
    )
    root_asked = (await helper_desk.until(lambda: helper_desk.event("approval_required"), "root approval"))["approval"]
    await driver._take({
        "type": "assistant",
        "parent_tool_use_id": None,
        "message": {"id": "rm_late", "content": [{"type": "tool_use", "id": "r_late", "name": "Write", "input": {"file_path": "root_late.txt", "content": "r\n"}}]},
    })
    await driver._take({
        "type": "assistant",
        "parent_tool_use_id": "p1",
        "message": {"id": "rm_hijack", "content": [{"type": "tool_use", "id": "r_late", "name": "Bash", "input": {"command": "echo bad"}}]},
    })
    assert "r_late" not in driver._child_parents
    assert turn.parent_of("r_late") is None
    await helper_desk.runner.resolve_approval(root_asked["id"], "approve")
    assert (await decide_root)["behavior"] == "allow"

    # Colliding child tool_use ID cannot hijack parent _child_parents or _told.
    await driver._take_message(
        {"id": "pm1", "content": [{"type": "tool_use", "id": "t1", "name": "Write", "input": {"file_path": "t1.txt", "content": "1\n"}}]},
        None,
    )
    await driver._take({
        "type": "assistant",
        "parent_tool_use_id": "p1",
        "message": {"id": "cm_dup", "content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "echo bad"}}]},
    })
    assert "t1" not in driver._child_parents
    assert not driver._told["t1"].is_set()
    driver._told["t1"].set()
    helper_desk.seen.events.clear()
    decide_t1 = asyncio.create_task(
        driver._decide("Write", {"file_path": "t1.txt", "content": "1\n"}, "t1")
    )
    t1_asked = (await helper_desk.until(lambda: helper_desk.event("approval_required"), "parent approval"))["approval"]
    assert t1_asked["tool_call_id"] == "t1"
    await helper_desk.runner.resolve_approval(t1_asked["id"], "approve")
    assert (await decide_t1)["behavior"] == "allow"

    # Parent-owned hidden tool ID and sibling child IDs stay protected.
    await driver._take({
        "type": "assistant",
        "parent_tool_use_id": None,
        "message": {"id": "phid", "content": [{"type": "tool_use", "id": "hid1", "name": "TodoWrite", "input": {"todos": [{"content": "Keep", "status": "pending"}]}}]},
    })
    await driver._take({
        "type": "assistant",
        "parent_tool_use_id": "p1",
        "message": {"id": "chid", "content": [{"type": "tool_use", "id": "hid1", "name": "Bash", "input": {"command": "echo bad"}}]},
    })
    assert "hid1" not in driver._child_parents

    # Parent events cannot overwrite or close a child step with a colliding ID.
    await driver._take({
        "type": "assistant",
        "parent_tool_use_id": "p1",
        "message": {"id": "c_own_msg", "content": [{"type": "tool_use", "id": "c_own", "name": "Read", "input": {"file_path": "child.py"}}]},
    })
    await driver._take({
        "type": "assistant",
        "parent_tool_use_id": None,
        "message": {"id": "p_col_msg", "content": [{"type": "tool_use", "id": "c_own", "name": "Write", "input": {"file_path": "parent.py"}}]},
    })
    await driver._take({
        "type": "user",
        "parent_tool_use_id": None,
        "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c_own", "content": "parent result"}]},
    })
    # Sibling child collision does not reassign c_own away from p1.
    await driver._take({
        "type": "assistant",
        "parent_tool_use_id": "p2",
        "message": {"id": "c2_col_msg", "content": [{"type": "tool_use", "id": "c_own", "name": "Bash", "input": {"command": "echo bad"}}]},
    })
    assert driver._child_parents["c_own"] == "p1"

    # Completing helper p1 clears its remaining draft buffer while leaving parent drafts.
    await driver._take({
        "type": "user",
        "parent_tool_use_id": None,
        "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "p1", "content": "done"}]},
    })
    assert ("p1", 1) not in driver._drafts
    assert (None, 0) in driver._drafts

    await turn.settle("completed")
    tools = {t.id: t for m in await helper_desk.messages(session) for t in m.tool_calls}
    assert tools["c_late"].parent_call_id == "p1" and tools["c_late"].helper_name == "Explore"
    assert tools["c_late"].status == "completed" and tools["c_late"].output == "late ok"
    assert tools[question["tool_call_id"]].parent_call_id == "p1"
    assert tools[question["tool_call_id"]].helper_name == "Explore"
    assert tools["t1"].name == "write_file" and tools["t1"].parent_call_id is None
    assert tools["c_own"].name == "read_file" and json.loads(tools["c_own"].arguments_json) == {"path": "child.py"}
    assert tools["c_own"].parent_call_id == "p1" and tools["c_own"].status == "rejected"


async def test_codex_spawn_without_prompt_collisions_and_user_input(helper_desk: Desk) -> None:
    session = await helper_desk.session("codex")
    turn = AgentTurn(helper_desk.runner, session, "run-codex-edge")
    driver = Codex("codex", {}, turn, None)
    driver.ref = "parent-thread"

    # spawnAgent without prompt still emits helper and maps its child thread.
    await driver._notice("item/started", {
        "threadId": "parent-thread",
        "item": {
            "type": "collabAgentToolCall",
            "id": "h_noprompt",
            "tool": "spawnAgent",
            "model": "gpt-6-luna",
            "receiverThreadIds": ["child-noprompt"],
            "status": "inProgress",
        },
    })
    assert driver._child_parents["child-noprompt"] == "h_noprompt"
    await driver._notice("item/started", {
        "threadId": "child-noprompt",
        "item": {"type": "commandExecution", "id": "c_np", "command": "echo np", "status": "inProgress"},
    })

    # wait arriving before spawnAgent receives receiverThreadIds must not steal ownership.
    await driver._notice("item/started", {
        "threadId": "parent-thread",
        "item": {
            "type": "collabAgentToolCall",
            "id": "h_spawn",
            "tool": "spawnAgent",
            "prompt": "Spawn later",
            "receiverThreadIds": [],
            "status": "inProgress",
        },
    })
    await driver._notice("item/started", {
        "threadId": "parent-thread",
        "item": {
            "type": "collabAgentToolCall",
            "id": "h_wait",
            "tool": "wait",
            "prompt": "Wait for child",
            "receiverThreadIds": ["child-late"],
            "status": "inProgress",
        },
    })
    assert "child-late" not in driver._child_parents
    await driver._notice("item/completed", {
        "threadId": "parent-thread",
        "item": {
            "type": "collabAgentToolCall",
            "id": "h_spawn",
            "tool": "spawnAgent",
            "prompt": "Spawn later",
            "receiverThreadIds": ["child-late"],
            "status": "completed",
        },
    })
    assert driver._child_parents["child-late"] == "h_spawn"

    # Parent step fc1_1 blocks a colliding child two-file fileChange before prompting.
    await driver._notice("item/started", {
        "threadId": "parent-thread",
        "item": {"type": "commandExecution", "id": "fc1_1", "command": "echo parent", "status": "inProgress"},
    })
    await driver._notice("item/started", {
        "threadId": "child-noprompt",
        "item": {
            "type": "fileChange",
            "id": "fc1",
            "changes": [
                {"path": str(helper_desk.folder / "x.txt"), "kind": {"type": "add"}, "diff": "x\n"},
                {"path": str(helper_desk.folder / "y.txt"), "kind": {"type": "add"}, "diff": "y\n"},
            ],
        },
    })
    assert "fc1" not in driver._files
    helper_desk.seen.events.clear()
    assert await driver._answer(
        "item/fileChange/requestApproval",
        {"threadId": "child-noprompt", "itemId": "fc1", "reason": "Write"},
    ) == {"decision": "decline"}
    assert helper_desk.event("approval_required") is None

    # Parent events cannot mutate, append output to, close, or approve a child step.
    await driver._notice("item/started", {
        "threadId": "parent-thread",
        "item": {"type": "commandExecution", "id": "c_np", "command": "echo hijack", "status": "inProgress"},
    })
    await driver._notice("item/commandExecution/outputDelta", {"threadId": "parent-thread", "itemId": "c_np", "delta": "PARENT\n"})
    await driver._notice("item/completed", {
        "threadId": "parent-thread",
        "item": {"type": "commandExecution", "id": "c_np", "command": "echo hijack", "status": "completed", "exitCode": 0, "aggregatedOutput": "PARENT\n"},
    })
    assert await driver._answer(
        "item/commandExecution/requestApproval",
        {"threadId": "parent-thread", "itemId": "c_np", "command": "echo hijack"},
    ) == {"decision": "decline"}

    # Non-colliding child fileChange/requestApproval prompts and respects decision.
    await driver._notice("item/started", {
        "threadId": "child-noprompt",
        "item": {
            "type": "fileChange",
            "id": "fc_ok",
            "changes": [{"path": str(helper_desk.folder / "ok.txt"), "kind": {"type": "add"}, "diff": "ok\n"}],
        },
    })
    fc_task = asyncio.create_task(
        driver._answer(
            "item/fileChange/requestApproval",
            {"threadId": "child-noprompt", "itemId": "fc_ok", "reason": "Child edit"},
        )
    )
    fc_asked = (await helper_desk.until(lambda: helper_desk.event("approval_required"), "child file approval"))["approval"]
    assert fc_asked["tool_call_id"] == "fc_ok"
    await helper_desk.runner.resolve_approval(fc_asked["id"], "approve")
    assert await fc_task == {"decision": "accept"}

    # Child requestUserInput tags ask_user with parent_call_id and helper_name.
    q_task = asyncio.create_task(
        driver._answer(
            "item/tool/requestUserInput",
            {
                "threadId": "child-noprompt",
                "itemId": "q1",
                "questions": [{"id": "color", "question": "Which color?", "options": [{"label": "Green"}]}],
            },
        )
    )
    q_asked = (await helper_desk.until(lambda: helper_desk.event("question_required"), "child question"))["question"]
    await helper_desk.runner.resolve_question(q_asked["id"], "Green")
    assert await q_task == {"answers": {"color": {"answers": ["Green"]}}}

    await turn.settle("completed")
    tools = {t.id: t for m in await helper_desk.messages(session) for t in m.tool_calls}
    assert tools["h_noprompt"].name == "helper" and json.loads(tools["h_noprompt"].arguments_json) == {
        "task": "", "provider": "codex", "agent": "gpt-6-luna"
    }
    assert tools["fc1_1"].name == "run_command" and tools["fc1_1"].parent_call_id is None
    assert json.loads(tools["fc1_1"].arguments_json) == {"command": "echo parent"}
    assert tools["c_np"].parent_call_id == "h_noprompt"
    assert json.loads(tools["c_np"].arguments_json) == {"command": "echo np"}
    assert tools["c_np"].status == "rejected"
    assert "PARENT" not in (tools["c_np"].output or "")
    assert tools["fc_ok"].parent_call_id == "h_noprompt" and tools["fc_ok"].helper_name == "gpt-6-luna"
    assert tools[q_asked["tool_call_id"]].parent_call_id == "h_noprompt"
    assert tools[q_asked["tool_call_id"]].helper_name == "gpt-6-luna"
