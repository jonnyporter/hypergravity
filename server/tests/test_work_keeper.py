"""What the helper finds out about the work of its sessions, with the real engine and real folders."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_agents import Desk, desk  # noqa: F401

from hypergravity_server import git_work, words
from hypergravity_server.config import ServerConfig
from hypergravity_server.db import Database
from hypergravity_server.engine import Engine, EngineGone, EngineProblem, find_engine
from hypergravity_server.lmstudio import LMStudioClient
from hypergravity_server.main import create_app
from hypergravity_server.models import SessionSummary, Work
from hypergravity_server.work_keeper import WorkKeeper

BUILT = find_engine()
needs_engine = pytest.mark.skipif(BUILT is None, reason="The engine is not built: swift build --package-path engine")


def git(folder: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=folder, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture(autouse=True)
def _alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = tmp_path / "gitconfig"
    settings.write_text("[user]\nname = Test\nemail = test@localhost\n[init]\ndefaultBranch = main\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(settings))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("HYPERGRAVITY_DB", str(tmp_path / "home" / "test.db"))
    if BUILT is not None:
        monkeypatch.setenv("HYPERGRAVITY_ENGINE", str(BUILT))


def make_repo(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    git(folder, "init", "-q")
    (folder / "a.txt").write_text("".join(f"line {number}\n" for number in range(1, 21)))
    (folder / "b.txt").write_text("b\n")
    (folder / ".gitignore").write_text("build/\n")
    git(folder, "add", "-A")
    git(folder, "commit", "-qm", "First")
    return folder.resolve()


def put(folder: Path, number: int, text: str) -> None:
    """Changes one line of a.txt."""
    lines = (folder / "a.txt").read_text().splitlines()
    lines[number - 1] = text
    (folder / "a.txt").write_text("\n".join(lines) + "\n")


class Office:
    """A desk in a folder with Git, and someone who keeps the state of the work."""

    def __init__(self, desk: Desk) -> None:
        self.desk, self.repo = desk, make_repo(desk.folder)
        self.keeper = WorkKeeper(desk.runner, Engine())

    async def work(self, session: SessionSummary) -> Work:
        now = await self.desk.runner.db.get_session(session.id)
        assert now is not None
        work = self.keeper.with_work(self.desk.runner.with_status(now)).work
        assert work is not None
        return work

    async def until(self, session: SessionSummary, true: Callable[[Work], Any], seconds: float = 10) -> Work:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if true(work := await self.work(session)):
                return work
            await asyncio.sleep(0.02)
        raise AssertionError(f"It stayed {await self.work(session)}")

    async def heard(self, why: str) -> None:
        """The apps that have the session open are told, without asking."""
        events = self.desk.seen.events
        await self.desk.until(lambda: any(e["type"] == "work_updated" and e["work"]["why"] == why for e in events), why)

    async def settled(self, session: SessionSummary) -> Work:
        """Once nothing in it is looked at any more."""
        return await self.until(session, lambda work: "looking" not in work.model_dump_json())

    async def writes(self, session: SessionSummary) -> None:
        """The stand-in writes hello.txt, after a yes."""
        self.desk.seen.events.clear()
        await self.desk.runner.handle_user_message(session.id, "write")
        asked = await self.desk.until(lambda: self.desk.event("approval_required"), "a question")
        await self.desk.runner.resolve_approval(asked["approval"]["id"], "approve")
        assert await self.desk.done(session) == "completed"

    async def step(self, session: SessionSummary, name: str, arguments: str, does: Callable[[], Any]) -> None:
        """A step of a tool, as the agents tell about it."""
        tool = {"id": f"t{time.monotonic_ns()}", "name": name, "arguments_json": arguments}
        tell = self.desk.runner.broadcaster.broadcast
        await tell(session.id, {"type": "tool_call_started", "tool_call": {**tool, "status": "running"}})
        does()
        await tell(session.id, {"type": "tool_call_updated", "tool_call": {**tool, "status": "completed"}})
        await asyncio.gather(*self.keeper._live(session.id).commands)

    async def copy(self) -> SessionSummary:
        id = f"{time.monotonic_ns():032x}"
        folder = await git_work.make_copy(str(self.repo), id)
        made = await self.desk.runner.db.create_session(
            session_id=id, title="New session", workspace_path=folder, copy_of=str(self.repo), agent_id="claude",
            agent_mode="agent", model_id="default",
        )  # fmt: skip
        self.desk.runner.broadcaster.connect(id, self.desk.seen)  # type: ignore[arg-type]
        await self.keeper.created(made)
        return made


@pytest.fixture
async def office(desk: Desk) -> AsyncIterator[Office]:  # noqa: F811
    if BUILT is None:
        pytest.skip("The engine is not built: swift build --package-path engine")
    office = Office(desk)
    yield office
    await desk.runner.shutdown()
    await office.keeper.close()


async def test_from_the_question_to_the_change(office: Office) -> None:
    session = await office.desk.session("claude")
    # Someone else has work of their own in the same folder.
    put(office.repo, 1, "by hand")
    assert (await office.work(session)).why == "new"

    await office.desk.runner.handle_user_message(session.id, "write")
    work = await office.until(session, lambda work: work.state == "needs_you")
    assert (work.why, work.line, work.next and work.next.do) == ("approval", words.wants_to_write("hello.txt"), "allow")
    assert work.asks is not None and [other.do for other in work.also] == ["refuse"]
    await office.heard("approval")
    await office.desk.runner.resolve_approval(work.asks.id, "approve")
    assert await office.desk.done(session) == "completed"

    work = await office.settled(session)
    assert (work.state, work.why, work.line) == ("ready", "no_checks", words.changed_without_checks(1))
    assert work.next is not None and work.next.do == "commit"
    assert work.changes is not None and (work.changes.files, work.changes.added) == (1, 1)
    assert not work.seen
    assert (office.keeper.is_own(session, "hello.txt"), office.keeper.is_own(session, "a.txt")) == (True, False)

    await office.heard("no_checks")


async def test_an_answer_is_ready_until_someone_has_read_it(office: Office) -> None:
    session = await office.desk.session("claude")
    await office.desk.says(session, "hello")
    work = await office.settled(session)
    assert (work.state, work.why, work.changes) == ("ready", "answered", None)
    before = await office.desk.runner.db.get_session(session.id)
    await office.keeper.seen(session.id)
    assert (await office.work(session)).state == "done"
    # Reading is no news, so its place in the list stays.
    after = await office.desk.runner.db.get_session(session.id)
    assert before and after and before.updated_at == after.updated_at
    await office.desk.says(session, "again")
    assert (await office.work(session)).state == "ready"


async def test_a_question_waits_for_a_person(office: Office) -> None:
    session = await office.desk.session("claude")
    await office.desk.runner.handle_user_message(session.id, "ask")
    work = await office.until(session, lambda work: work.why == "question")
    assert (work.state, work.line, work.next and work.next.do) == ("needs_you", "Which colour?", "answer")
    assert work.asks is not None
    await office.desk.runner.resolve_question(work.asks.id, "Red")
    assert await office.desk.done(session) == "completed"


async def test_a_command_owns_what_changed_while_it_ran(office: Office) -> None:
    one, two = await office.desk.session("claude"), await office.desk.session("claude")
    for session in (one, two):
        await office.keeper.before_message(session, begins_run=True)
    put(office.repo, 1, "by hand")
    await asyncio.sleep(0.1)

    def builds() -> None:
        (office.repo / "made.txt").write_text("made\n")
        (office.repo / "build").mkdir()
        (office.repo / "build" / "out.o").write_text("ignored")
        (office.repo / "b.txt").unlink()

    await office.step(one, "run_command", '{"command": "make"}', builds)
    assert sorted(office.keeper._records[one.id].touched) == ["b.txt", "made.txt"]
    assert office.keeper._records[two.id].touched == []

    # What it commits is its own too, and also what another session writes meanwhile is not.
    async def writes_too() -> None:
        path = office.repo / "two.txt"
        await office.step(two, "write_file", '{"path": "two.txt"}', lambda: path.write_text("two\n"))

    await office.desk.runner.broadcaster.broadcast(one.id, {"type": "tool_call_started", "tool_call": {
        "id": "c", "name": "run_command", "arguments_json": "{}", "status": "running"}})  # fmt: skip
    await writes_too()
    (office.repo / "more.txt").write_text("more\n")
    git(office.repo, "add", "more.txt")
    git(office.repo, "commit", "-qm", "More", "more.txt")
    await office.desk.runner.broadcaster.broadcast(one.id, {"type": "tool_call_updated", "tool_call": {
        "id": "c", "name": "run_command", "arguments_json": "{}", "status": "completed"}})  # fmt: skip
    await asyncio.gather(*office.keeper._live(one.id).commands)
    assert sorted(office.keeper._records[one.id].touched) == ["b.txt", "made.txt", "more.txt"]
    assert office.keeper._records[two.id].touched == ["two.txt"]


async def test_main_changes_the_same_line(office: Office) -> None:
    session = await office.copy()
    copy = Path(session.workspace_path)
    await office.writes(session)
    put(copy, 5, "from the copy")
    work = await office.until(session, lambda work: work.changes is not None and work.changes.files == 2)
    assert (work.state, work.next and work.next.do) == ("ready", "land")
    await office.keeper.seen(session.id)

    began = time.monotonic()
    put(office.repo, 5, "from main")
    git(office.repo, "commit", "-qam", "The same line")
    work = await office.until(session, lambda work: work.why == "clash")
    assert time.monotonic() - began < 10
    assert (work.state, work.line, work.seen) == ("needs_you", words.main_changed_same_lines("main", ["a.txt"]), False)
    assert work.next is not None and work.next.do == "fix_clash"
    await office.heard("clash")


async def test_arrives_in_main_and_a_new_piece_begins(office: Office) -> None:
    session = await office.copy()
    await office.writes(session)
    await git_work.commit(session.workspace_path, "Say hello")
    git(office.repo, "merge", "-q", "--no-ff", "-m", "Bring it in", git(Path(session.workspace_path), "branch", "--show-current"))
    work = await office.until(session, lambda work: work.why == "in_main")
    assert (work.state, work.line) == ("done", words.all_in_main(1, "main"))
    assert work.next is not None and (work.next.do, work.next.quiet) == ("clean_up", True)
    assert work.main is not None and work.main.state == "in_main"

    # The next message begins something new. Until it changes a file there is only an answer.
    await office.desk.says(session, "hello")
    work = await office.settled(session)
    assert (work.why, work.changes) == ("answered", None)
    put(Path(session.workspace_path), 3, "new work")
    work = await office.until(session, lambda work: work.why == "no_checks")
    assert work.changes is not None and work.changes.files == 1


async def test_a_merge_that_drops_lines(office: Office) -> None:
    session = await office.copy()
    copy = Path(session.workspace_path)
    await office.writes(session)
    put(copy, 5, "a line that matters")
    await git_work.commit(str(copy), "Change it")
    git(office.repo, "merge", "-q", "--no-ff", "--no-commit", git(copy, "branch", "--show-current"))
    put(office.repo, 5, "line 5")
    git(office.repo, "commit", "-qam", "Bring it in")
    work = await office.until(session, lambda work: work.why == "lost")
    assert (work.state, work.line) == ("needs_you", words.lines_lost(1, "main"))
    assert work.next is not None and work.next.do == "show_lost"


async def test_a_folder_without_git(office: Office, tmp_path: Path) -> None:
    folder = tmp_path / "my-site"
    folder.mkdir()
    made = await office.desk.runner.db.create_session(
        title="New session", workspace_path=str(folder), agent_id="claude", agent_mode="auto", model_id="default"
    )
    await office.desk.says(made, "write")
    work = await office.settled(made)
    assert (work.state, work.why, work.line) == ("ready", "changed", words.changed_in_folder(1, "my-site"))
    assert (work.checks, work.clash, work.main) == (None, None, None)
    await office.keeper.seen(made.id)
    assert (await office.work(made)).state == "done"


async def test_all_of_it_is_there_after_a_restart(office: Office) -> None:
    session = await office.copy()
    await office.writes(session)
    before = await office.settled(session)
    await office.keeper.close()

    put(Path(session.workspace_path), 7, "while nobody was there")
    office.keeper = WorkKeeper(office.desk.runner, Engine())
    await office.keeper.start()
    assert (await office.work(session)).line == before.line
    # Looks again as soon as somebody wants to know.
    work = await office.until(session, lambda work: work.changes is not None and work.changes.files == 2)
    assert work.state == "ready"


async def test_a_used_up_limit(office: Office) -> None:
    await office.desk.runner.agents.settled()
    session = await office.desk.session("claude")
    assert await office.desk.says(session, "fail") == "error"
    work = await office.settled(session)
    assert (work.state, work.why) == ("needs_you", "limit")
    assert work.next is not None and (work.next.do, work.next.agent) == ("switch", "antigravity")


async def test_without_the_engine_everything_else_goes_on(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setenv("HYPERGRAVITY_ENGINE", "none")
    keeper = WorkKeeper(desk.runner, Engine())
    make_repo(desk.folder)
    session = await desk.session("claude", agent_mode="auto")
    assert await desk.says(session, "write") == "completed"
    now = await desk.runner.db.get_session(session.id)
    assert now is not None
    work = keeper.work_for(desk.runner.with_status(now))
    assert (work.state, work.why, work.line) == ("ready", "changed", words.changed_in_folder(1, "project"))
    assert (work.changes, work.main) == (None, None)
    await keeper.close()


# Over the API


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(
        config=ServerConfig(token="key-of-some-length", default_workspace=str(tmp_path)),
        db=Database(tmp_path / "home" / "test.db"),
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        enable_mdns=False,
        enable_wormhole=False,
    )
    with TestClient(app) as client:
        client.headers["Authorization"] = "Bearer key-of-some-length"
        yield client


@needs_engine
def test_the_api_serves_the_state(client: TestClient, tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "plums")
    made = client.post("/api/sessions", json={"workspace_path": str(repo), "own_copy": True}).json()
    assert (made["work"]["state"], made["work"]["why"]) == ("done", "new")
    base = f"/api/sessions/{made['id']}"
    listed = client.get("/api/sessions").json()["sessions"]
    assert [entry["work"]["why"] for entry in listed] == ["new"]
    assert client.get(base).json()["session"]["work"] == listed[0]["work"]
    assert client.patch(base, json={"title": "Plums"}).json()["work"]["why"] == "new"
    assert client.post(f"{base}/seen").json()["work"]["seen"] is True
    assert client.post("/api/sessions/nobody/seen").status_code == 404
    assert client.post(f"{base}/seen", headers={"Authorization": ""}).status_code == 401

    put(Path(made["workspace_path"]), 4, "four")
    assert [file["is_own"] for file in client.get(f"{base}/changes").json()["files"]] == [True]
    shared = client.post("/api/sessions", json={"workspace_path": str(repo)}).json()
    put(repo, 4, "four")
    assert [f["is_own"] for f in client.get(f"/api/sessions/{shared['id']}/changes").json()["files"]] == [None]
    assert client.delete(base).json()["deleted"] is True


def test_a_long_list_answers_at_once(client: TestClient, tmp_path: Path) -> None:
    async def fill() -> None:
        db = client.app.state.db  # type: ignore[attr-defined]
        for number in range(200):
            made = await db.create_session(
                title=f"Session {number}", workspace_path=str(tmp_path), agent_id="claude", agent_mode="agent",
                model_id="default",
            )  # fmt: skip
            await client.app.state.work.created(made)  # type: ignore[attr-defined]

    assert client.portal is not None
    client.portal.call(fill)
    times = []
    for _ in range(3):
        began = time.monotonic()
        sessions = client.get("/api/sessions").json()["sessions"]
        times.append(time.monotonic() - began)
    assert len(sessions) == 200 and all(session["work"]["why"] == "new" for session in sessions)
    print(f"MEASURED list of 200: {min(times) * 1000:.0f} ms")
    assert min(times) < 0.5


# The client


@needs_engine
async def test_answers_many_side_by_side_and_comes_back_after_an_end(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "plums")
    engine = Engine()
    try:
        put(repo, 2, "two")
        answers = await asyncio.gather(*(engine.ask("facts", path=str(repo)) for _ in range(6)))
        assert [[file["path"] for file in answer["files"]] for answer in answers] == [["a.txt"]] * 6
        with pytest.raises(EngineProblem):
            await engine.ask("facts", path=str(tmp_path / "nowhere"))

        heard: list[str] = []
        engine.on_change = heard.append
        await engine.watch([str(repo)])
        assert engine._process is not None
        pid = engine._process._process.pid
        # Ends in the middle of a question. The answer comes all the same.
        asking = asyncio.create_task(engine.ask("facts", path=str(repo)))
        await asyncio.sleep(0)
        os.kill(pid, 9)
        assert (await asking)["is_repo"]
        # The folders are watched again too.
        await asyncio.sleep(2.5)
        put(repo, 3, "three")
        for _ in range(500):
            if heard:
                break
            await asyncio.sleep(0.01)
        assert heard and heard[0] == str(repo)
    finally:
        await engine.close()


async def test_is_left_alone_when_it_keeps_ending(tmp_path: Path) -> None:
    program = tmp_path / "hypergravity-engine"
    program.write_text(f"#!{sys.executable}\nimport sys\nopen({str(tmp_path / 'starts')!r}, 'a').write('x')\nsys.exit('Broken')\n")
    program.chmod(0o755)
    engine = Engine(program)
    for _ in range(4):
        with pytest.raises(EngineGone):
            await engine.ask("facts", path="/")
    assert len((tmp_path / "starts").read_text()) == 3
    await engine.close()


async def test_a_question_does_not_wait_forever(tmp_path: Path) -> None:
    program = tmp_path / "hypergravity-engine"
    program.write_text(f"#!{sys.executable}\nimport sys\nfor line in sys.stdin:\n    open({str(tmp_path / 'told')!r}, 'a').write(line)\n")
    program.chmod(0o755)
    engine = Engine(program)
    with pytest.raises(EngineProblem, match=words.TOOK_TOO_LONG):
        await engine.ask("facts", path="/", limit=0.5)
    for _ in range(200):
        if (tmp_path / "told").read_text().count("\n") == 2:
            break
        await asyncio.sleep(0.01)
    assert '"cancel"' in (tmp_path / "told").read_text().splitlines()[1]
    await engine.close()
