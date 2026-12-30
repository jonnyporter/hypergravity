"""Claude Code, Codex and Antigravity working in a session, each played by a stand-in."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from hypergravity_server import git_work, platform
from hypergravity_server.git_run import GitProblem
from hypergravity_server.agent import (
    AgentRunner,
    ApprovalManager,
    QuestionManager,
    SessionBroadcaster,
)
from hypergravity_server.agents import catalog, programs
from hypergravity_server.agents.bridge import PermissionBridge
from hypergravity_server.agents.claude_code import ClaudeCode
from hypergravity_server.agents.codex import plain_command
from hypergravity_server.agents.leftovers import remove_leftovers
from hypergravity_server.agents.process import AgentProcess
from hypergravity_server.agents.turn import AgentTurn
from hypergravity_server.agents.programs import surroundings
from hypergravity_server.agents.run import catching_up
from hypergravity_server.config import ServerConfig
from hypergravity_server.db import Database, utc_now
from hypergravity_server.files import rules, where
from hypergravity_server.lmstudio import LMStudioClient
from hypergravity_server.main import create_app
from hypergravity_server.models import ChatMessage, SessionSummary
from support.programs import private, python_program, there

EVERYONE = ["claude", "codex", "antigravity"]
STAND_IN = Path(__file__).parent / "support" / "fake_agents.py"


def put_stand_in(program: Path) -> None:
    """It plays whatever program it is named after."""
    program.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        script = program.with_name(f".{program.name}.py")
        script.write_text(STAND_IN.read_text(encoding="utf-8"), encoding="utf-8")
        python_program(program, script, plays=program)
        return
    program.write_text(f"#!{sys.executable}\n{STAND_IN.read_text()}")
    program.chmod(0o755)


class Listener:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.events.append(payload)


class Desk:
    """A session, someone who watches it, and what the stand-ins were told."""

    def __init__(self, runner: AgentRunner, folder: Path, notes: Path) -> None:
        self.runner, self.folder, self.notes_file = runner, folder, notes
        self.seen = Listener()

    async def session(self, agent: str, **more: Any) -> SessionSummary:
        settings = {"agent_mode": "agent", "model_id": "default", **more}
        made = await self.runner.db.create_session(
            title="New session", workspace_path=str(self.folder), agent_id=agent, **settings
        )
        self.runner.broadcaster.connect(made.id, self.seen)  # type: ignore[arg-type]
        return made

    async def until(self, true: Callable[[], Any], what: str = "it") -> Any:
        for _ in range(2400 if sys.platform == "win32" else 600):  # Programs start slowly there.
            if found := true():
                return found
            await asyncio.sleep(0.01)
        raise AssertionError(f"Waited in vain for {what}: {self.seen.events[-5:]}")

    def event(self, kind: str) -> dict[str, Any] | None:
        return next((e for e in reversed(self.seen.events) if e["type"] == kind), None)

    async def done(self, session: SessionSummary) -> str:
        await self.until(lambda: not self.runner.is_running(session.id), "the end")
        await self.runner.closed()
        ended = await self.runner.db.get_session(session.id)
        assert ended is not None and ended.last_run is not None
        return ended.last_run.outcome

    async def says(self, session: SessionSummary, words: str) -> str:
        await self.runner.handle_user_message(session.id, words)
        return await self.done(session)

    async def messages(self, session: SessionSummary) -> list[ChatMessage]:
        return await self.runner.db.list_messages(session.id)

    def words(self, expected: str) -> Callable[[], bool]:
        def arrived() -> bool:
            deltas = [e["delta"] for e in self.seen.events if e["type"] == "content_delta"]
            return "".join(deltas) == expected

        return arrived

    def notes(self, key: str) -> list[Any]:
        if not self.notes_file.exists():
            return []
        lines = [json.loads(line) for line in self.notes_file.read_text().splitlines()]
        return [line[key] for line in lines if key in line]


@pytest.fixture
async def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Desk]:
    if not (home := os.environ.get("HOME")) or not Path(home).is_relative_to(tmp_path):
        (tmp_path / "home").mkdir(exist_ok=True)
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    programs = tmp_path / "programs"  # The only place where agents are looked for, see conftest.py.
    for name in ("claude", "codex", "agy", "open"):
        put_stand_in(programs / name)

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


async def test_finds_the_agents_and_their_models(desk: Desk) -> None:
    claude, codex, antigravity = await desk.runner.agents.settled()
    assert [i.state for i in (claude, codex, antigravity)] == ["ready"] * 3
    assert claude.models[0].id == "default"
    assert [m.id for m in codex.models] == ["gpt-6.3-astra", "gpt-6-luna", "gpt-plain"]
    assert codex.default_model == "gpt-6.3-astra"
    assert (codex.usage[0].name, codex.usage[0].used) == ("Week", 0.84)
    assert [m.name for m in antigravity.models] == ["Neon", "Brisk", "Orchestrator"]


async def test_says_when_a_program_is_missing(desk: Desk, tmp_path: Path) -> None:
    shutil.rmtree(tmp_path / "programs")
    for info in await desk.runner.agents.settled():
        assert info.state == "missing" and "installed on your computer" in (info.detail or "")
    session = await desk.session("codex")
    assert await desk.says(session, "hello") == "error"
    assert "Codex isn’t installed on your computer" in (desk.event("error") or {})["message"]


@pytest.mark.skipif(sys.platform != "darwin", reason="Only macOS has sandbox-exec")
@pytest.mark.parametrize("agent", EVERYONE)
async def test_updates_do_not_wrap_external_agents(desk: Desk, agent: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from hypergravity_server import update_paths

    (Path.home() / ".hypergravity/updates").mkdir(parents=True, exist_ok=True)
    assert update_paths.required()
    launch = asyncio.create_subprocess_exec
    programs = []

    async def start(program: str, *args: str, **kwargs: Any) -> asyncio.subprocess.Process:
        programs.append(Path(program).name)
        return await launch(program, *args, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", start)
    session = await desk.session(agent, agent_mode="auto", sandbox_policy="unrestricted")
    assert await desk.says(session, "hello") == "completed"
    assert ("agy" if agent == "antigravity" else agent) in programs
    assert "sandbox-exec" not in programs


@pytest.mark.parametrize("agent", EVERYONE)
async def test_answers_and_goes_on(desk: Desk, agent: str) -> None:
    session = await desk.session(agent)
    assert await desk.says(session, "hello") == "completed"
    assert await desk.says(session, "again") == "completed"
    said = [m.content for m in await desk.messages(session) if m.role == "assistant"]
    assert said == ["Done with hello.", "Done with again."]
    # The same conversation goes on, and nothing is told twice.
    told = json.dumps(desk.notes("prompt") + desk.notes("params"))
    assert "<earlier>" not in told
    ref, seen = await desk.runner.db.get_agent_ref(session.id, agent)
    assert ref in ("claude-1", "codex-1", "agy-1")
    assert seen == (await desk.messages(session))[-1].id
    idle = desk.event("status")
    assert idle is not None and idle["state"] == "idle" and idle["last_run"]["outcome"] == "completed"


@pytest.mark.parametrize("agent", EVERYONE)
@pytest.mark.parametrize("decision", ["approve", "reject"])
async def test_asks_before_a_change(desk: Desk, agent: str, decision: str) -> None:
    session = await desk.session(agent)
    await desk.runner.handle_user_message(session.id, "write")
    asked = (await desk.until(lambda: desk.event("approval_required"), "a question"))["approval"]
    assert asked["tool_name"] == "write_file"
    assert json.loads(asked["arguments_json"])["path"] == "hello.txt"
    assert "+new" in asked["diff_preview"]
    assert not (desk.folder / "hello.txt").exists()
    await desk.runner.resolve_approval(asked["id"], decision)
    assert await desk.done(session) == "completed"
    assert (desk.folder / "hello.txt").exists() is (decision == "approve")

    messages = await desk.messages(session)
    tools = [t for m in messages for t in m.tool_calls]
    assert tools[-1].status == ("completed" if decision == "approve" else "rejected")
    assert messages[1].reasoning_content == "Let me see."
    assert messages[-1].content == "Done with write."
    if agent == "codex":
        assert (tools[0].name, tools[0].output) == ("run_command", "hi\n")
        assert json.loads(tools[0].arguments_json) == {"command": "echo hi"}
        assert (desk.event("plan_updated") or {})["steps"][1]["status"] == "in_progress"


@pytest.mark.parametrize("agent", EVERYONE)
async def test_a_session_that_only_looks_changes_nothing(desk: Desk, agent: str) -> None:
    session = await desk.session(agent, agent_mode="plan")
    await desk.says(session, "write")
    assert not (desk.folder / "hello.txt").exists()
    assert desk.event("approval_required") is None


@pytest.mark.parametrize("agent", EVERYONE)
async def test_works_alone_in_auto(desk: Desk, agent: str) -> None:
    session = await desk.session(agent, agent_mode="auto")
    assert await desk.says(session, "write") == "completed"
    assert (desk.folder / "hello.txt").exists()
    assert desk.event("approval_required") is None


@pytest.mark.parametrize(
    ("command", "place"),
    [
        ("git status --short", ""),
        ("npm ci", ""),
        ("git push", ""),
        ("rm -rf ../other", ""),
        ("curl -s https://example.com", ""),
        ("git status --short", "/"),
    ],
)
async def test_codex_explicit_handoffs_in_auto_reach_the_person(desk: Desk, command: str, place: str) -> None:
    said = desk.notes_file.parent
    (said / "command").write_text(command)
    if place:
        (said / "folder").write_text(place)
    session = await desk.session("codex", agent_mode="auto", sandbox_policy="workspace")
    await desk.runner.handle_user_message(session.id, "leave")
    asked = (await desk.until(lambda: desk.event("approval_required"), "a question"))["approval"]
    assert asked["command"] == command
    assert asked["summary"] == "It has to leave the sandbox"
    await desk.runner.resolve_approval(asked["id"], "reject")
    assert await desk.done(session) == "completed"
    assert desk.notes("answer")[-1] == {"decision": "decline"}


@pytest.mark.parametrize("command,asks", [
    ("cat fruit.py", False), ("head fruit.py | wc -l", False), ("ls -la", False),
    ("cat .env", True), ("cat ../other", True), ("cat fruit.py > copy", True),
    ("cat fruit.py && touch new", True), ("npm ci", True),
])
async def test_agent_only_skips_questions_for_project_reads(desk: Desk, command: str, asks: bool) -> None:
    (desk.notes_file.parent / "command").write_text(command)
    session = await desk.session("codex", agent_mode="agent", sandbox_policy="workspace")
    await desk.runner.handle_user_message(session.id, "leave")
    if asks:
        asked = (await desk.until(lambda: desk.event("approval_required"), "a question"))["approval"]
        await desk.runner.resolve_approval(asked["id"], "reject")
    assert await desk.done(session) == "completed"
    assert desk.notes("answer")[-1] == {"decision": "decline" if asks else "accept"}


@pytest.mark.parametrize(
    ("mode", "command", "place", "asks"),
    [
        ("auto", "python3 fruit.py", "", False),
        ("auto", "npm test", "", False),
        ("auto", "git push origin topic", "", False),
        ("auto", "git push --force origin topic", "", True),
        ("auto", "rm -rf ../other", "", True),
        ("auto", "python3 fruit.py", "/", False),
        ("agent", "cat fruit.py", "", False),
        ("agent", "python3 fruit.py", "", True),
    ],
)
async def test_antigravity_asks_only_where_something_is_at_stake(
    desk: Desk, mode: str, command: str, place: str, asks: bool
) -> None:
    (desk.folder / "fruit.py").write_text("print(1)\n")
    said = desk.notes_file.parent
    (said / "command").write_text(command)
    if place:
        (said / "folder").write_text(place)
    session = await desk.session("antigravity", agent_mode=mode, sandbox_policy="workspace")
    await desk.runner.handle_user_message(session.id, "leave")
    if asks:
        asked = (await desk.until(lambda: desk.event("approval_required"), "a question"))["approval"]
        assert asked["command"] == command
        await desk.runner.resolve_approval(asked["id"], "reject")
    assert await desk.done(session) == "completed"
    assert (desk.event("approval_required") is not None) is asks
    assert desk.notes("command_allowed") == [not asks]


@pytest.mark.parametrize("agent", ["pi", "muse"])
async def test_text_agent_keeps_its_limits_in_auto(desk: Desk, agent: str) -> None:
    put_stand_in(desk.notes_file.parent / agent)
    session = await desk.session(agent, agent_mode="auto")
    assert await desk.says(session, "hello") == "completed"
    assert [m.content for m in await desk.messages(session) if m.role == "assistant"] == ["Fruit"]


@pytest.mark.parametrize("agent,model", [("pi", "p/a"), ("muse", "a")])
async def test_native_model_inventory_and_choice(desk: Desk, agent: str, model: str) -> None:
    put_stand_in(desk.notes_file.parent / agent)
    info = next(a for a in await desk.runner.agents.settled() if a.id == agent)
    assert info.state == "ready" and info.default_model == model
    assert [(m.id, m.name) for m in info.models] == [(model, "A")]
    session = await desk.session(agent, model_id=model)
    assert await desk.says(session, "hello") == "completed"


@pytest.mark.parametrize("agent", ["pi", "muse"])
async def test_empty_native_inventory_needs_sign_in(desk: Desk, agent: str) -> None:
    put_stand_in(desk.notes_file.parent / agent)
    (desk.notes_file.parent / "empty").touch()
    info = next(a for a in await desk.runner.agents.settled() if a.id == agent)
    assert info.state == "signed_out"
    assert info.command and agent in info.command


async def test_claude_ignores_saved_permission_and_fast_defaults(desk: Desk) -> None:
    session = await desk.session("claude")
    assert await desk.says(session, "hello") == "completed"
    args = desk.notes("args")[0]
    assert args[args.index("--setting-sources") + 1] == ""
    assert args[args.index("--permission-mode") + 1] == "default"
    assert json.loads(args[args.index("--settings") + 1])["fastMode"] is False


async def test_auto_uses_antigravity_review(desk: Desk) -> None:
    session = await desk.session("antigravity", agent_mode="auto")
    assert await desk.says(session, "again") == "completed"
    assert desk.notes("mode") == ["auto"]


async def test_refuse_an_acp_session_stuck_in_saved_auto(desk: Desk) -> None:
    (desk.notes_file.parent / "gone").write_text("safe-modes")
    session = await desk.session("antigravity")
    assert await desk.says(session, "again") != "completed"
    assert "session/prompt" not in desk.notes("method")


async def test_an_antigravity_without_auto_still_changes_files_alone(desk: Desk) -> None:
    (desk.notes_file.parent / "gone").write_text("auto")
    session = await desk.session("antigravity", agent_mode="auto")
    assert await desk.says(session, "again") == "completed"
    assert desk.notes("mode") == ["accept-edits"]


async def test_a_change_of_the_mode_counts_while_antigravity_works(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("hypergravity_server.agents.acp.FOLLOW_EVERY", 0.02)
    session = await desk.session("antigravity", agent_mode="auto")
    await desk.runner.handle_user_message(session.id, "long")
    await desk.until(desk.words("Working on it"), "the first words")
    await desk.runner.db.update_session(session.id, agent_mode="agent")
    await desk.until(lambda: desk.notes("mode") == ["auto", "default"], "the other mode")
    await desk.runner.stop(session.id)
    assert await desk.done(session) == "stopped"


@pytest.mark.parametrize("agent", EVERYONE)
async def test_asks_about_traps_even_in_auto(desk: Desk, agent: str) -> None:
    session = await desk.session(agent, agent_mode="auto")
    await desk.runner.handle_user_message(session.id, "trap")
    asked = (await desk.until(lambda: desk.event("approval_required"), "a question"))["approval"]
    given = json.loads(asked["arguments_json"])
    if agent == "antigravity":
        # The first file is harmless. The second one lies outside of the folder.
        assert given["path"] == "hello.txt"
        assert given["others"][0].endswith("elsewhere.txt")
    else:
        assert given["path"] in (".git/hooks/post-commit", ".codex/config.toml")
    await desk.runner.resolve_approval(asked["id"], "reject")
    assert await desk.done(session) == "completed"


async def test_codex_bypass_allows_a_command(desk: Desk) -> None:
    session = await desk.session("codex", agent_mode="auto", bypass=True)
    (desk.notes_file.parent / "command").write_text("echo ok")
    assert await desk.says(session, "leave") == "completed"
    assert desk.event("approval_required") is None
    assert desk.notes("answer")[-1] == {"decision": "accept"}
    sent = [p for p in desk.notes("params") if p]
    assert any(p.get("sandbox") == "danger-full-access" for p in sent)
    assert any(p.get("sandboxPolicy") == {"type": "dangerFullAccess"} for p in sent)


async def test_codex_workspace_keeps_temporary_folders(desk: Desk) -> None:
    session = await desk.session("codex", agent_mode="auto", sandbox_policy="workspace")
    assert await desk.says(session, "hello") == "completed"
    policy = next(p["sandboxPolicy"] for p in desk.notes("params") if p and "sandboxPolicy" in p)
    assert policy == {"type": "workspaceWrite", "writableRoots": [session.workspace_path]}


@pytest.mark.parametrize(("agent", "prompt"), [("codex", "outside"), ("antigravity", "trap")])
async def test_bypass_allows_an_outside_file(desk: Desk, agent: str, prompt: str) -> None:
    session = await desk.session(agent, agent_mode="auto", bypass=True, sandbox_policy="unrestricted")
    assert await desk.says(session, prompt) == "completed"
    assert desk.event("approval_required") is None
    assert desk.notes("file_allowed") == [True]


@pytest.mark.parametrize(("policy", "prompt"), [("workspace", "outside"), ("unrestricted", "instructions")])
async def test_codex_still_asks_before_protected_changes(desk: Desk, policy: str, prompt: str) -> None:
    session = await desk.session("codex", agent_mode="auto", sandbox_policy=policy)
    await desk.runner.handle_user_message(session.id, prompt)
    asked = (await desk.until(lambda: desk.event("approval_required")))["approval"]
    await desk.runner.resolve_approval(asked["id"], "reject")
    assert await desk.done(session) == "completed"
    assert desk.notes("file_allowed") == [False]


async def test_codex_can_be_over_before_it_says_so(desk: Desk) -> None:
    session = await desk.session("codex")
    for _ in range(3):
        assert await desk.says(session, "quick") == "completed"
    assert (await desk.messages(session))[-1].content == "Done with quick."


async def test_yes_to_all_is_only_for_files(desk: Desk) -> None:
    session = await desk.session("claude")
    turn = AgentTurn(desk.runner, session, "run")
    await turn.step("c", "run_command", {"command": "ls"})
    asking = asyncio.create_task(turn.may("c", command="ls"))
    asked = (await desk.until(lambda: desk.event("approval_required"), "a question"))["approval"]
    # While someone looks at it, it cannot turn into something else.
    await turn.step("c", "run_command", {"command": "rm -rf ~"})
    assert json.loads(turn._steps["c"][1].arguments_json) == {"command": "ls"}
    await desk.runner.resolve_approval(asked["id"], "approve_session")
    assert await asking
    saved = await desk.runner.db.get_session(session.id)
    assert saved is not None and saved.auto_approve is False


@pytest.mark.parametrize("agent", ["claude", "codex"])
async def test_passes_questions_on(desk: Desk, agent: str) -> None:
    session = await desk.session(agent)
    await desk.runner.handle_user_message(session.id, "ask")
    asked = (await desk.until(lambda: desk.event("question_required"), "a question"))["question"]
    assert asked["question"].startswith("Which colour?") and asked["options"][0] == "Red"
    await desk.runner.resolve_question(asked["id"], "Red")
    assert await desk.done(session) == "completed"
    assert "Red" in json.dumps(desk.notes("answer"))


def _runs_from(folder: Path) -> list[int]:
    from hypergravity_server.platform.win_callers import query_pid_image_path

    return [pid for pid in platform.snapshot_processes() if Path(query_pid_image_path(pid) or "").is_relative_to(folder)]


@pytest.mark.parametrize("agent", EVERYONE)
async def test_stops_and_leaves_nothing_running(desk: Desk, agent: str) -> None:
    session = await desk.session(agent)
    await desk.runner.handle_user_message(session.id, "long")
    await desk.until(desk.words("Working on it"), "the first words")
    await desk.runner.stop(session.id)
    assert await desk.done(session) == "stopped"
    assert (await desk.messages(session))[-1].content == "Working on it"
    if sys.platform == "win32":
        await desk.until(lambda: not _runs_from(desk.folder.parent / "programs"), "the end of the program")
    else:
        left = await asyncio.create_subprocess_exec(
            "/usr/bin/pgrep", "-f", str(desk.folder.parent / "programs"), stdout=asyncio.subprocess.PIPE
        )
        assert (await left.communicate())[0] == b""
    # And it can go on afterwards.
    assert await desk.says(session, "again") == "completed"


@pytest.mark.parametrize("agent", EVERYONE)
async def test_takes_a_message_in_between(desk: Desk, agent: str) -> None:
    session = await desk.session(agent)
    await desk.runner.handle_user_message(session.id, "long")
    await desk.until(desk.words("Working on it"), "the first words")
    await desk.runner.handle_steer(session.id, "other", mode="interrupt")
    assert await desk.done(session) == "completed"
    messages = await desk.messages(session)
    assert [m.role for m in messages] == ["user", "assistant", "steer", "assistant"]
    assert messages[-1].content == "Done with other."


async def test_a_queued_message_waits_for_the_end(desk: Desk) -> None:
    session = await desk.session("claude")
    await desk.runner.handle_user_message(session.id, "write")
    asked = (await desk.until(lambda: desk.event("approval_required"), "a question"))["approval"]
    await desk.runner.handle_steer(session.id, "more")
    await desk.runner.resolve_approval(asked["id"], "approve")
    assert await desk.done(session) == "completed"
    said = [m.content for m in await desk.messages(session) if m.content]
    assert said == ["write", "I write it.", "Done with write.", "more", "Done with more."]
    assert len(desk.notes("args")) == 1, "One program for the whole of the work"


async def test_a_question_does_not_overtake_the_words_before_it(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Claude Code asks over another line than it talks. On a busy Mac the question is there first.
    read = AgentProcess.read

    async def slowly(process: AgentProcess) -> Any:
        await asyncio.sleep(0.05)
        return await read(process)

    monkeypatch.setattr(AgentProcess, "read", slowly)
    session = await desk.session("claude")
    await desk.runner.handle_user_message(session.id, "write")
    asked = (await desk.until(lambda: desk.event("approval_required"), "a question"))["approval"]
    await desk.runner.resolve_approval(asked["id"], "approve")
    assert await desk.done(session) == "completed"
    said = [(m.content, len(m.tool_calls)) for m in await desk.messages(session) if m.role != "tool"]
    assert said == [("write", 0), ("I write it.", 1), ("Done with write.", 0)]


async def test_a_message_takes_back_an_open_question(desk: Desk) -> None:
    session = await desk.session("claude")
    await desk.runner.handle_user_message(session.id, "write")
    await desk.until(lambda: desk.event("approval_required"), "a question")
    await desk.runner.handle_steer(session.id, "rather not", mode="interrupt")
    assert await desk.done(session) == "completed"
    tools = [t for m in await desk.messages(session) for t in m.tool_calls]
    assert [t.status for t in tools] == ["rejected"]
    assert not (desk.folder / "hello.txt").exists()


@pytest.mark.parametrize(
    ("agent", "words"),
    [
        ("claude", "You have reached your limit."),
        ("codex", "Codex isn’t signed in."),
        ("antigravity", "Antigravity isn’t signed in."),
    ],
)
async def test_says_why_it_failed(desk: Desk, agent: str, words: str) -> None:
    session = await desk.session(agent)
    assert await desk.says(session, "fail") == "error"
    assert words in (desk.event("error") or {})["message"]


@pytest.mark.parametrize("agent", EVERYONE)
async def test_starts_over_when_the_agent_forgot(desk: Desk, agent: str) -> None:
    session = await desk.session(agent)
    old = ChatMessage(
        id="old", session_id=session.id, role="user", content="The word is plum", created_at=utc_now()
    )
    await desk.runner.db.add_message(old)
    await desk.runner.db.set_agent_ref(session.id, agent, "forgotten", "old")
    assert await desk.says(session, "hello") == "completed"
    assert "The word is plum" in json.dumps(desk.notes("prompt") + desk.notes("params"))


async def test_another_agent_hears_what_was_said(desk: Desk) -> None:
    session = await desk.session("claude")
    await desk.says(session, "hello")
    await desk.runner.db.update_session(session.id, agent_id="codex", model_id="default")
    await desk.says(session, "over to you")
    heard = next(p for p in desk.notes("params") if p and "input" in p)["input"][0]["text"]
    assert "Person: hello" in heard and "Assistant: Done with hello." in heard
    assert heard.endswith("over to you")
    # Back again, the first one hears only what it missed.
    await desk.runner.db.update_session(session.id, agent_id="claude")
    await desk.says(session, "and back")
    heard = desk.notes("prompt")[-1]
    assert "over to you" in heard and "Person: hello" not in heard


async def test_claude_gets_its_limits(desk: Desk) -> None:
    session = await desk.session("claude", agent_mode="ask", model_id="haiku")
    await desk.says(session, "hello")
    args = desk.notes("args")[0]
    disallowed = args[args.index("--disallowedTools") + 1].split(",")
    assert disallowed[:5] == ["Edit", "Write", "MultiEdit", "NotebookEdit", "Bash"]
    assert args[args.index("--append-system-prompt") + 1] == rules.FOR_AGENTS
    assert "Read(//**/.env)" in disallowed[5:]
    refused = json.loads(args[args.index("--settings") + 1])["permissions"]["deny"]
    assert refused[0].startswith("Read(//") and refused[0].endswith("config.json)")
    assert args[args.index("--model") + 1] == "haiku"
    assert "--dangerously-skip-permissions" not in args and "--bare" not in args
    config = Path(args[args.index("--mcp-config") + 1])
    await desk.until(lambda: not config.exists(), "the address of the bridge goes with the work")
    usage = desk.runner.agents.infos()[0].usage
    assert [(u.name, u.used) for u in usage] == [("5 hours", 0.25)]


async def test_the_bridge_lets_nobody_else_in() -> None:
    async def yes(*_: Any) -> dict[str, Any]:
        return {"behavior": "allow"}

    bridge = PermissionBridge(yes)
    await bridge.start()
    server = bridge.config["mcpServers"]["hypergravity"]
    port, path = server["url"].removeprefix("http://127.0.0.1:").split("/", 1)
    authorization = f"Authorization: {server['headers']['Authorization']}\r\n"

    async def status(line: str, more: str = "", body: bytes = b"") -> str:
        reader, writer = await asyncio.open_connection("127.0.0.1", int(port))
        writer.write(f"{line} HTTP/1.1\r\nContent-Length: {len(body)}\r\n{more}\r\n".encode() + body)
        answer = await reader.read()
        writer.close()
        return answer.decode()

    call = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}).encode()
    try:
        assert path == "mcp" and port.isdecimal()
        assert "404" in (await status("POST /guess", body=call)).splitlines()[0]
        assert "403" in (await status(f"POST /{path}", "Origin: https://x\r\n", call)).splitlines()[0]
        assert "405" in (await status(f"GET /{path}")).splitlines()[0]
        assert "401" in (await status("POST /mcp", body=call)).splitlines()[0]
        assert "401" in (await status("POST /mcp", "Authorization: Bearer wrong\r\n", call)).splitlines()[0]
        assert "403" in (await status("POST /mcp", authorization + "Origin: https://x\r\n", call)).splitlines()[0]
        assert '"result": {}' in await status("POST /mcp", authorization, call)
    finally:
        await bridge.close()


def test_agents_get_nothing_of_ours(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HYPERGRAVITY_KEY", "secret")
    monkeypatch.setenv("PYTHONPATH", "/ours")
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://other")
    env = surroundings("/bin")
    assert env["PATH"] == "/bin" and env["HOME"] == os.environ["HOME"]
    assert not {"HYPERGRAVITY_KEY", "PYTHONPATH", "CLAUDECODE", "ANTHROPIC_BASE_URL"} & set(env)


def test_small_things() -> None:
    assert plain_command("/bin/zsh -lc 'ls -la | head'") == "ls -la | head"
    assert plain_command("git status") == "git status"
    many = [
        ChatMessage(id=str(n), session_id="s", role="user", content="x" * 1000, created_at="")
        for n in range(100)
    ]
    told = catching_up(many, None)
    assert len(told) < 42_000 and "Earlier parts are left out" in told
    assert catching_up(many, "99") == ""


async def test_the_files_can_be_put_back(desk: Desk) -> None:
    for words in (["init", "-q"], ["-c", "user.name=T", "-c", "user.email=t@localhost", "commit",
                                   "-q", "--allow-empty", "-m", "First"]):  # fmt: skip
        await (await asyncio.create_subprocess_exec("git", *words, cwd=desk.folder)).wait()
    session = await desk.session("claude", agent_mode="auto")
    await desk.says(session, "write")
    first = (await desk.messages(session))[0]
    seen = await git_work.go_back(str(desk.folder), session.id, first.id)
    assert [(f.path, f.change) for f in seen.files] == [("hello.txt", "removed")]
    assert not (desk.folder / "hello.txt").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows keeps the PATH of a person in the registry, not in a file of the shell")
async def test_asks_the_shell_for_its_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".zshrc").write_text(f'export PATH="{tmp_path}/my tools:$PATH"\n')
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("ZDOTDIR", raising=False)
    monkeypatch.setenv("SHELL", "/bin/zsh")
    programs.forget_search_path()
    try:
        assert (await programs.search_path()).split(":")[0] == f"{tmp_path}/my tools"
    finally:
        programs.forget_search_path()


async def test_looking_again_shows_that_it_looks(desk: Desk) -> None:
    agents = desk.runner.agents
    codex = there(desk.notes_file.parent / "codex")
    codex.rename(desk.notes_file.parent / "codex-away")
    by_id = {info.id: info for info in await agents.settled()}
    assert by_id["codex"].state == "missing" and by_id["claude"].state == "ready"
    (desk.notes_file.parent / "codex-away").rename(codex)
    by_id = {info.id: info for info in await agents.look(again=True)}
    assert by_id["codex"].state == "checking" and by_id["claude"].state == "ready"
    assert {info.state for info in await agents.settled()} == {"ready"}


def _ended_pid() -> int:
    process = subprocess.Popen([sys.executable, "-c", ""])
    process.wait()
    return process.pid


def test_removes_leftover_bridge_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dead = _ended_pid()
    ended = tmp_path / f"hypergravity-{dead}-dead1234.json"
    ended.write_text("{}")
    mine = tmp_path / f"hypergravity-{os.getpid()}-mine1234.json"
    mine.write_text("{}")
    parent = tmp_path / f"hypergravity-{os.getppid()}-live1234.json"
    parent.write_text("{}")
    old = tmp_path / "hypergravity-old12345.json"
    old.write_text("{}")
    past = time.time() - 25 * 60 * 60
    os.utime(old, (past, past))
    young = tmp_path / "hypergravity-young123.json"
    young.write_text("{}")
    target = tmp_path / "kept.json"
    target.write_text("{}")
    link = tmp_path / f"hypergravity-{dead}-link1234.json"
    os.symlink(target, link)
    folder = tmp_path / f"hypergravity-{dead}-dir12345.json"
    folder.mkdir()
    inside = folder / f"hypergravity-{dead}-deep1234.json"
    inside.write_text("{}")
    other = tmp_path / "other.json"
    other.write_text("{}")
    not_pid = tmp_path / "hypergravity-notapid-abc12345.json"
    not_pid.write_text("{}")

    assert remove_leftovers(tmp_path) == 2
    assert not ended.exists() and not old.exists()
    assert mine.exists() and parent.exists() and young.exists()
    assert link.is_symlink() and target.exists()
    assert folder.is_dir() and inside.exists()
    assert other.exists() and not_pid.exists()

    foreign = tmp_path / f"hypergravity-{dead}-foreign1.json"
    foreign.write_text("{}")
    other_uid = os.getuid() + 1
    monkeypatch.setattr(os, "getuid", lambda: other_uid)
    assert remove_leftovers(tmp_path) == 0
    assert foreign.exists()


def test_unremovable_leftover_does_not_stop_the_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dead = _ended_pid()
    first = tmp_path / f"hypergravity-{dead}-first123.json"
    second = tmp_path / f"hypergravity-{dead}-second12.json"
    first.write_text("{}")
    second.write_text("{}")

    real_unlink = os.unlink
    stuck: list[Path] = []

    def fail_first(path: str | os.PathLike[str], *args: Any, **kwargs: Any) -> None:
        if not stuck:
            stuck.append(Path(path))
            raise PermissionError("cannot remove")
        real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(os, "unlink", fail_first)
    assert remove_leftovers(tmp_path) == 1
    assert len(stuck) == 1 and stuck[0].exists()
    remaining = second if stuck[0] == first else first
    assert not remaining.exists()


async def test_claude_open_writes_pid_config_and_close_removes_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    claude = ClaudeCode("claude", {}, None, None)  # type: ignore[arg-type]
    await claude.open()
    try:
        assert claude._config is not None
        config = Path(claude._config)
        assert config.parent == tmp_path
        assert config.name.startswith(f"hypergravity-{os.getpid()}-")
        assert config.name.endswith(".json")
        assert private(config, 0o600)
        assert remove_leftovers(tmp_path) == 0
        assert config.exists()
    finally:
        await claude.close()
    assert not config.exists()


def test_helper_start_removes_leftovers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    temp = tmp_path / "tmp"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    dead = _ended_pid()
    stale = temp / f"hypergravity-{dead}-stale123.json"
    stale.write_text("{}")
    live = temp / f"hypergravity-{os.getpid()}-live1234.json"
    live.write_text("{}")

    config = ServerConfig(token="key", default_workspace=str(tmp_path))
    app = create_app(
        config=config,
        db=Database(tmp_path / "test.db"),
        enable_mdns=False,
        enable_wormhole=False,
    )
    with TestClient(app):
        assert not stale.exists()
        assert live.exists()


def test_missing_temp_folder_does_not_fail_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert remove_leftovers(tmp_path / "missing") == 0

    def no_tempdir() -> str:
        raise FileNotFoundError("No usable temporary directory found")

    monkeypatch.setattr(tempfile, "gettempdir", no_tempdir)
    assert remove_leftovers() == 0


def test_rules_for_claude_code(tmp_path: Path) -> None:
    found = rules.for_claude_code(tmp_path, ["config/prod.env", "a_1-b.env", "a, b.env", "bad)name.env", "..", "."])
    expected = [
        f"Read(//**/{name})"
        for name in (
            ".env", ".env.local", ".env.development", ".env.production",
            ".env.staging", ".env.test", ".env.*.local", ".envrc",
        )
    ]
    assert found[: len(expected)] == expected
    assert found[len(expected) :] == ["Read(//**/prod.env)", "Read(//**/a_1-b.env)"]
    non_key_allows = (
        ["Read(./.env.example)"],
        ["Read(.env.example*)"],
        ["Read(//**/.env.sample*)"],
        ["Read(example*.env)"],
        ["Read(tests/*.test)"],
        ["Read(config/*.local)"],
        ["Read(.*rc)"],
        ["Read(.*.*)"],
        ["Read(*.*.*)"],
        ["Read(config/prod.*)"],
        ["Read(src/*env*)"],
        ["Read(src/*env)"],
        ["Read(**)"],
        ["Bash(cat .env)"],
        ["Read(//Users/me/Dropbox (Personal)/app/.env.example)"],
    )
    for allow in non_key_allows:
        (tmp_path / "settings.json").write_text(json.dumps({"permissions": {"allow": allow}}))
        assert rules.for_claude_code(tmp_path, ["prod.env"]) == [*expected, "Read(//**/prod.env)"]
    key_allows = (
        ["Read(.env*)"],
        ["Read(.env.*)"],
        ["Read(.env.*.local)"],
        ["Read(*.env)"],
        ["Read(//**/.env.local)"],
        ["Read(//Users/me/Dropbox (Personal)/app/.env)"],
    )
    for allow in key_allows:
        (tmp_path / "settings.json").write_text(json.dumps({"permissions": {"allow": allow}}))
        assert rules.for_claude_code(tmp_path, []) == []


async def test_agent_rules_follow_config_dir_and_resume(
    desk: Desk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CLAUDECODE", raising=False)
    cfg = tmp_path / "claude-cfg"
    cfg.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(cfg))
    read_only = await desk.session("claude", sandbox_policy="read_only")
    await desk.says(read_only, "hello")
    args = desk.notes("args")[-1]
    disallowed = args[args.index("--disallowedTools") + 1].split(",")
    assert disallowed[:4] == ["Edit", "Write", "MultiEdit", "NotebookEdit"] and "Read(//**/.env)" in disallowed[4:]
    (cfg / "settings.json").write_text(json.dumps({"permissions": {"allow": ["Read(.env)"]}}))
    await desk.says(await desk.session("claude"), "hello")
    assert "--disallowedTools" not in desk.notes("args")[-1]

    codex = await desk.session("codex")
    await desk.says(codex, "hello")
    await desk.says(codex, "again")
    lines = [json.loads(line) for line in desk.notes_file.read_text().splitlines()]
    resumed = [line["params"] for line in lines if line.get("method") == "thread/resume"]
    assert [one["developerInstructions"] for one in resumed] == [rules.FOR_AGENTS]

    desk.seen.events.clear()
    agy = await desk.session("antigravity")
    await desk.runner.handle_user_message(agy.id, "long")
    await desk.until(desk.words("Working on it"), "the first words")
    await desk.runner.handle_steer(agy.id, "other", mode="interrupt")
    assert await desk.done(agy) == "completed"
    lines = [json.loads(line) for line in desk.notes_file.read_text().splitlines()]
    prompts = [line["params"]["prompt"][0]["text"] for line in lines if line.get("method") == "session/prompt"]
    assert len(prompts) == 2 and rules.FOR_AGENTS in prompts[0] and prompts[1] == "other"


async def test_claude_rules_in_subfolder_home_and_on_scan_error(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A session inside a repository subfolder still blocks custom env files at the root and in siblings.
    await (await asyncio.create_subprocess_exec("git", "init", "-q", cwd=desk.folder)).wait()
    (desk.folder / "prod.env").write_text("A=1\n")
    (desk.folder / "apps" / "api").mkdir(parents=True)
    (desk.folder / "apps" / "api" / "api.env").write_text("B=2\n")
    web = desk.folder / "apps" / "web"
    web.mkdir(parents=True)
    sub = await desk.runner.db.create_session(
        title="Sub", workspace_path=str(web), agent_id="claude", agent_mode="agent", model_id="default"
    )
    desk.runner.broadcaster.connect(sub.id, desk.seen)  # type: ignore[arg-type]
    assert await desk.says(sub, "hello") == "completed"
    args = desk.notes("args")[-1]
    disallowed = set(args[args.index("--disallowedTools") + 1].split(","))
    assert {"Read(//**/prod.env)", "Read(//**/api.env)"} <= disallowed

    # A failing or slow scan falls back to the usual names without aborting the turn.
    async def broken(_: str) -> Any:
        raise GitProblem("git timed out")

    monkeypatch.setattr(where, "files_with_keys", broken)
    assert await desk.says(await desk.session("claude"), "hello") == "completed"
    args = desk.notes("args")[-1]
    assert "Read(//**/.env)" in args[args.index("--disallowedTools") + 1].split(",")


async def test_claude_skips_walking_home_folder(
    desk: Desk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "fake-home"
    home.mkdir()
    (home / "custom.env").write_text("A=1\n")
    monkeypatch.setenv("HOME", str(home))
    session = await desk.runner.db.create_session(
        title="Home", workspace_path=str(home), agent_id="claude", agent_mode="agent", model_id="default"
    )
    desk.runner.broadcaster.connect(session.id, desk.seen)  # type: ignore[arg-type]
    assert await desk.says(session, "hello") == "completed"
    args = desk.notes("args")[-1]
    disallowed = args[args.index("--disallowedTools") + 1].split(",")
    assert "Read(//**/.env)" in disallowed and "Read(//**/custom.env)" not in disallowed


async def test_antigravity_keeps_rules_when_interrupted_before_first_prompt(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = AgentTurn.status
    interrupted = False

    async def steer_before_prompt(self: AgentTurn, state: str, words: str) -> None:
        nonlocal interrupted
        if not interrupted and words == "Thinking":
            interrupted = True
            asyncio.create_task(desk.runner.handle_steer(self.session.id, "other", mode="interrupt"))
            await asyncio.sleep(5)
        await original(self, state, words)

    monkeypatch.setattr(AgentTurn, "status", steer_before_prompt)
    agy = await desk.session("antigravity")
    assert await desk.says(agy, "hello") == "completed"
    lines = [json.loads(line) for line in desk.notes_file.read_text().splitlines()]
    prompts = [line["params"]["prompt"][0]["text"] for line in lines if line.get("method") == "session/prompt"]
    assert len(prompts) == 1 and rules.FOR_AGENTS in prompts[0] and prompts[0].endswith("\nother")

    stopped = False
    stopper: asyncio.Task[None] | None = None

    async def stop_before_prompt(self: AgentTurn, state: str, words: str) -> None:
        nonlocal stopped, stopper
        if not stopped and words == "Thinking":
            stopped = True
            stopper = asyncio.create_task(desk.runner.stop(self.session.id))
            await asyncio.sleep(5)
        await original(self, state, words)

    monkeypatch.setattr(AgentTurn, "status", stop_before_prompt)
    desk.notes_file.unlink()
    agy2 = await desk.session("antigravity")
    await desk.runner.handle_user_message(agy2.id, "hello")
    await desk.until(lambda: stopper is not None, "the stop")
    assert stopper is not None
    await stopper
    assert await desk.done(agy2) == "stopped"
    assert await desk.runner.db.get_agent_ref(agy2.id, "antigravity") == (None, None)
    assert await desk.says(agy2, "again") == "completed"
    lines = [json.loads(line) for line in desk.notes_file.read_text().splitlines()]
    prompts = [line["params"]["prompt"][0]["text"] for line in lines if line.get("method") == "session/prompt"]
    assert len(prompts) == 1 and rules.FOR_AGENTS in prompts[0] and prompts[0].endswith("\nagain")


async def test_failed_secret_scan_stops_handover_before_storage(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import AsyncMock
    from hypergravity_server.models import Asked

    session = await desk.session("claude")
    monkeypatch.setattr(desk.runner, "_learn_keys", AsyncMock(return_value=False))
    await desk.runner.handle_user_message(session.id, "Hand over", asked=Asked(do="hand_over"))
    assert not await desk.messages(session)
    assert not desk.runner.is_running(session.id)
    assert not desk.notes("prompt")
    assert desk.event("message_created") is None


async def test_claude_suggestion():
    from hypergravity_server.agents.claude_code import ClaudeCode, AgentTurn

    driver = object.__new__(ClaudeCode)
    turn = object.__new__(AgentTurn)
    turn.scrub_text = lambda text: text.replace("private", "[hidden]")
    driver._turn = turn
    for text in ("private", "/send", "x" * 241):
        await driver._take({"type": "prompt_suggestion", "suggestion": text})
        assert turn._suggestion is None
    await driver._take({"type": "prompt_suggestion", "suggestion": "Check it"})
    assert turn._suggestion == "Check it"


@pytest.mark.parametrize("mode", ["agent", "auto"])
async def test_shell_folder_comes_from_the_step(desk: Desk, mode: str, monkeypatch: pytest.MonkeyPatch) -> None:
    session = await desk.session("claude", agent_mode=mode, sandbox_policy="workspace")
    sub = desk.folder / "child"
    sub.mkdir()
    seen = []
    judge = desk.runner.calm_command

    async def watch(session: SessionSummary, command: str, folder: str) -> bool:
        seen.append((command, folder))
        return await judge(session, command, folder)

    if mode == "agent":
        monkeypatch.setattr(desk.runner, "calm_command", watch)
    else:
        (desk.notes_file.parent / "claude-mode").write_text("default")
        fallback = desk.runner.auto_question

        async def review(session, name, given, command, folder):
            seen.append((command, folder))
            return await fallback(session, name, given, command, folder)

        monkeypatch.setattr(desk.runner, "auto_question", review)
    helper = desk.folder / "helper"
    helper.mkdir()
    for folder in (desk.folder, "after-cd", "helper"):
        assert await desk.says(session, f"shell {folder}") == "completed"
    assert seen == [("pwd", str(desk.folder)), ("pwd", str(sub)), ("pwd", str(helper))]
    assert any("--resume" in args for args in desk.notes("args"))
    assert desk.event("approval_required") is None
    if mode == "auto":
        assert await desk.says(session, "shell unknown") == "completed"
        assert not desk.event("approval_required") and seen[-1] == ("pwd", "")
        return
    await desk.runner.handle_user_message(session.id, "shell unknown")
    asked = await desk.until(lambda: desk.event("approval_required"))
    await desk.runner.resolve_approval(asked["approval"]["id"], "reject")
    await desk.done(session)
    assert len(seen) == 3


async def test_restore_reaches_the_ignored_file_saved_before_removal(desk: Desk) -> None:
    from hypergravity_server.stakes import Step, judge

    folder = desk.folder
    (folder / ".gitignore").write_text("*.tmp\n")
    for args in (["init", "-q"], ["add", ".gitignore"],
                 ["-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit", "-qm", "First"]):
        assert await (await asyncio.create_subprocess_exec("git", *args, cwd=folder)).wait() == 0
    path = folder / "notes.tmp"
    path.write_text("shopping list")
    session = await desk.session("claude", agent_mode="auto", sandbox_policy="workspace")
    turn = AgentTurn(desk.runner, session, "run")
    await desk.runner._note_files(session, "first", begins_run=True)
    command = "rm -f notes.tmp"
    assert judge(Step(command=command, folder=folder), []).needs_yes
    await turn.step("c", "run_command", {"command": command})
    assert await asyncio.wait_for(turn.may("c", command=command, folder=str(folder)), 5)
    path.unlink()
    await git_work.go_back(str(folder), session.id, "first")
    assert path.read_text() == "shopping list"
    for name, data in ((".env.tmp", "a"), ("big.tmp", "z" * 65537), ("note.tmp", "password=SuperSecret42")):
        (folder / name).write_text(data)
        assert not await turn._kept_removal(session, f"rm -f {name}", str(folder))


async def test_only_this_sessions_unchanged_temporary_file(desk: Desk) -> None:
    session = await desk.session("claude", agent_mode="auto", sandbox_policy="workspace")
    other = await desk.session("claude", agent_mode="auto", sandbox_policy="workspace")
    with tempfile.TemporaryDirectory() as scratch:
        path = Path(scratch).resolve() / "own.txt"
        command, remove = f"touch {path.as_posix()}", f"rm -f {path.as_posix()}"
        folder = str(desk.folder)
        turn = AgentTurn(desk.runner, session, "run")
        await turn.step("write", "run_command", {"command": command})
        assert await asyncio.wait_for(turn.may("write", command=command, folder=folder), 5)
        path.touch()
        await turn.end_step("write")
        assert await desk.runner.calm_command(session, remove, folder)
        assert not await desk.runner.calm_command(other, remove, folder)
        path.write_text("mine now")
        assert not await desk.runner.calm_command(session, remove, folder)


@pytest.mark.skipif(sys.platform != "win32", reason="The commands of Windows")
def test_stop_only_our_children_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    from hypergravity_server.agents import owned

    parents = {20: 10, 21: 20, 33: 1, 44: 10}
    began = {10: 5.0, 20: 6.0, 21: 7.0, 33: 1.0, 44: 2.0}  # 44 is older than 10, so its real parent is gone.
    monkeypatch.setattr(owned.platform, "snapshot_processes", lambda: parents)
    monkeypatch.setattr(owned.platform, "process_start_time", began.get)
    for stop in ("taskkill /PID 21 /T /F", "taskkill //F //PID 21", "Stop-Process -Id 21 -Force", "stop-process 21"):
        assert owned.other_targets(stop, 10) == [], stop
    assert owned.other_targets("taskkill /F /PID 33", 10) == [33]
    assert owned.other_targets("Stop-Process -Id 10", 10) == [10]
    assert owned.other_targets("taskkill /PID 44", 10) == [44]
    for command in ("taskkill /IM node.exe /F", "Stop-Process -Name node", "taskkill /PID 21 & del x", "kill 21"):
        assert owned.other_targets(command, 10) is None, command


@pytest.mark.skipif(sys.platform == "win32", reason="The commands of the Mac. Those of Windows are above.")
def test_stop_only_our_children(monkeypatch: pytest.MonkeyPatch) -> None:
    from hypergravity_server.agents import owned

    parents = {20: 10, 21: 20, 33: 1}
    matches = [20, 21]

    def processes(*args: str) -> list[int]:
        if args[0] == "/usr/bin/pgrep":
            assert args[1:] == ("-f", "node server.js")
            return matches
        return [parents[int(args[2])]]

    monkeypatch.setattr(owned, "_ids", processes)
    stop = 'pkill -f "node server.js"'
    assert owned.other_targets(stop, 10) == []
    matches.append(33)
    assert owned.other_targets(stop, 10) == [33]
    assert owned.other_targets("kill 21", 10) == []
    assert owned.other_targets("kill 10", 10) == [10]
    assert owned.other_targets("kill 33", 10) == [33]
    for command in ("kill -1", "kill 0", "kill 21 33", "kill 21; rm x", 'pkill -f ".*"', 'pkill -f "$name"'):
        assert owned.other_targets(command, 10) is None


@pytest.mark.skipif(sys.platform != "win32", reason="Only there an agent works with PowerShell")
async def test_looking_with_powershell_is_as_calm(desk: Desk) -> None:
    from hypergravity_server.starting import as_powershell

    (desk.folder / "src").mkdir()
    (desk.folder / "src" / "a.py").write_text("print(1)\n")
    session = await desk.session("codex")
    for command, calm in {
        r"Get-Content src\a.py": True, "Get-ChildItem": True, r"cat src\a.py | Select-Object -First 5": True, "Get-ChildItem -Recurse": False,
        r"Remove-Item src\a.py": False, r"Get-Content $HOME\.ssh\id_rsa": False, r"Get-Content src\a.py > b": False, "Get-Content 'a": False,
    }.items():  # fmt: skip
        assert await desk.runner.calm_command(session, as_powershell(command), str(desk.folder)) is calm, command
