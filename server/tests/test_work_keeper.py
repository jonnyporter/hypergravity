"""What the helper finds out about the work of its sessions, with the real engine and real folders."""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from office import Desk, Office, client, desk, git, make_repo, needs_engine, office, own_surroundings, put  # noqa: F401
from support.programs import script_program

from hypergravity_server import git_work, words, work_keeper
from hypergravity_server.engine import Engine, EngineGone, EngineProblem
from hypergravity_server.models import SessionSummary, UserQuestion, Work
from hypergravity_server.projects import Projects
from hypergravity_server.work_keeper import WorkKeeper


async def test_automatic_copy_has_packages_before_first_message(office: Office) -> None:
    repo = office.repo
    (repo / ".gitignore").write_text("node_modules/\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "Dependencies")
    (repo / "node_modules").mkdir()
    (repo / "node_modules/lib").write_text("available")
    session = await office.copy()
    path = Path(session.workspace_path) / "node_modules/lib"
    assert path.read_text() == "available"
    status = await office.desk.runner.db.get_copy_setup_run_for_session(session.id)
    assert status and status.line == words.cloned_folders(["node_modules"])
    path.write_text("worked on")
    await office.keeper.created(session)
    assert path.read_text() == "worked on"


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
    await asyncio.gather(*office.keeper.live(one.id).commands)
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
    # The merge can be recorded while its line-by-line verification is still running.
    work = await office.until(
        session, lambda work: work.why == "in_main" and work.main is not None and work.main.state != "looking"
    )
    assert (work.state, work.line) == ("done", words.all_in_main(1, "main"))
    assert work.next is not None and (work.next.do, work.next.quiet) == ("clean_up", True)
    assert work.main is not None and work.main.state == "in_main"

    # Even a fresh look must leave the previous merge in the previous piece.
    await office.desk.says(session, "hello")
    await office.keeper._look_now(session.id)
    work = await office.settled(session)
    assert (work.why, work.changes) == ("answered", None)
    put(Path(session.workspace_path), 3, "new work")
    work = await office.until(session, lambda work: work.why == "no_checks")
    assert work.changes is not None and work.changes.files == 1


async def test_work_is_followed_into_main_after_a_question_about_it(office: Office) -> None:
    session = await office.copy()
    await office.writes(session)
    await git_work.commit(session.workspace_path, "Say hello")
    await office.keeper._look_now(session.id)
    await office.desk.says(session, "is that all?")
    await office.settled(session)
    git(office.repo, "merge", "-q", "--no-ff", "-m", "Bring it in", git(Path(session.workspace_path), "branch", "--show-current"))
    work = await office.until(session, lambda work: work.why == "in_main")
    assert work.next is not None and work.next.do == "clean_up"
    await office.keeper._look_now(session.id)
    assert (await office.settled(session)).why == "in_main"


async def test_what_the_system_lost_is_found_within_one_round(office: Office, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(work_keeper, "_ROUND", 1.0)
    session = await office.copy()
    await office.writes(session)
    await office.settled(session)
    office.keeper._engine.on_change = lambda path: None  # From here on macOS tells nothing.
    record = office.keeper.record_of(session.id)
    assert record is not None and record.facts is not None
    before = record.facts.files
    put(Path(session.workspace_path), 5, "from another program")
    await office.desk.until(lambda: record.facts.files == before + 1, "the other file")


async def test_what_the_system_never_told_shows_to_the_one_who_has_it_in_front(office: Office) -> None:
    session = await office.copy()
    await office.writes(session)
    await office.settled(session)
    keeper = office.keeper
    keeper._engine.on_change = lambda path: None  # From here on macOS tells nothing.
    live, record = keeper.live(session.id), keeper.record_of(session.id)
    assert record is not None and record.facts is not None
    before = record.facts.files
    put(Path(session.workspace_path), 5, "from another program")

    def is_quiet() -> bool:
        return not live.is_looking and (live.later is None or live.later.done())

    await office.desk.until(is_quiet, "the looks from before")
    if record.facts.files > before:
        pytest.skip("macOS had told of it already")
    looked = live.looked_at
    keeper.is_in_front(session.id)
    assert is_quiet(), "A fresh picture is not made again"
    live.looked_at -= 60
    keeper.is_in_front(session.id)
    await office.desk.until(lambda: live.looked_at > looked and record.facts.files == before + 1, "the other file")
    await office.desk.until(is_quiet, "the end of that look")
    live.looked_at, live.look_took = live.looked_at - 60, 1.0
    keeper.is_in_front(session.id)
    assert is_quiet(), "A large project is looked at less often"


async def test_one_look_waits_however_often_someone_asks(office: Office) -> None:
    session = await office.copy()
    await office.writes(session)
    await office.settled(session)
    keeper, live = office.keeper, office.keeper.live(session.id)
    record = keeper.record_of(session.id)
    assert record is not None and record.facts is not None
    before = record.facts.files
    keeper._engine.on_change = lambda path: None
    await office.desk.until(lambda: live.later is None or live.later.done(), "the looks from before")
    asked: list[str] = []
    ask = keeper._engine.ask

    async def counts(do: str, **more: Any) -> Any:
        asked.append(do)
        return await ask(do, **more)

    keeper._engine.ask = counts  # type: ignore[method-assign]
    async with keeper.turn(record.project or record.folder):
        for _ in range(5):
            live.is_stale = True
            keeper._look(session.id)
            await asyncio.sleep(0)
        put(Path(session.workspace_path), 5, "changed while it waited")
        assert "facts" not in asked
    await office.desk.until(lambda: record.facts.files == before + 1, "the other file")
    await office.settled(session)
    assert asked.count("facts") == 1
    live.is_stale = True
    keeper._look(session.id)
    await office.desk.until(lambda: asked.count("facts") == 2, "a look at what came after")


async def test_a_commit_that_comes_before_the_first_look_is_followed_into_main(office: Office) -> None:
    session = await office.copy()
    copy = Path(session.workspace_path)
    put(copy, 5, "written by hand")
    # The commit is there before the note about the file has asked git where the folder stands.
    git(copy, "commit", "-qam", "Write by hand")
    await office.keeper.changed_by_hand(session, [("a.txt", None, "new")], ["a.txt"])
    await office.until(session, lambda work: work.why == "no_checks")
    git(office.repo, "merge", "-q", "--no-ff", "-m", "Bring it in", git(copy, "branch", "--show-current"))
    work = await office.until(session, lambda work: work.why == "in_main")
    assert work.next is not None and work.next.do == "clean_up"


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


async def _squashed(office: Office) -> tuple[SessionSummary, Path]:
    """A session whose work is in main as one commit, so that no merge names it."""
    session = await office.copy()
    copy = Path(session.workspace_path)
    await office.writes(session)
    put(copy, 5, "a line that matters")
    await git_work.commit(str(copy), "Change it")
    git(office.repo, "branch", "old")
    git(office.repo, "merge", "-q", "--squash", git(copy, "branch", "--show-current"))
    git(office.repo, "commit", "-qm", "Change it (#4)")
    work = await office.until(session, lambda work: work.why == "in_main")
    assert work.line == words.all_in_main(2, "main")
    return session, copy


def _drop_it(repo: Path) -> None:
    """The merge of an old branch, in which somebody keeps the old line."""
    git(repo, "checkout", "-q", "old")
    (repo / "b.txt").write_text("other work\n")
    git(repo, "commit", "-qam", "Other work")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "--no-commit", "old")
    put(repo, 5, "line 5")
    git(repo, "commit", "-qam", "Merge old")


async def _somebody_goes_on(repo: Path) -> None:
    """Long after anyone still watches a copy whose work is done."""
    await asyncio.sleep(3)
    (repo / "c.txt").write_text("somebody else\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Somebody else")


async def _is_seen_again(office: Office, session: SessionSummary) -> Work:
    """After the next look at the folder as it is now."""
    tip = git(Path(session.workspace_path), "rev-parse", "HEAD"), git(office.repo, "rev-parse", "main")
    record = office.keeper._records[session.id]
    return await office.until(session, lambda _: record.facts and (record.facts.tip, record.facts.target_tip) == tip)


async def test_squashed_work_is_still_followed_after_main_was_taken_in(office: Office) -> None:
    session, copy = await _squashed(office)
    await _somebody_goes_on(office.repo)
    git(copy, "merge", "-q", "--no-edit", "main")
    office.keeper.look_soon(session.id)
    work = await _is_seen_again(office, session)
    assert (work.why, work.line) == ("in_main", words.all_in_main(2, "main"))
    assert work.changes is not None and work.changes.files == 2

    _drop_it(office.repo)
    work = await office.until(session, lambda work: work.why == "lost")
    assert (work.state, work.line, work.seen) == ("needs_you", words.lines_lost(1, "main"), False)


async def test_what_was_in_main_is_asked_for_with_the_place_that_was_kept(office: Office) -> None:
    """When the folder itself shows nothing of the work any more, and does not remember it either."""
    session, copy = await _squashed(office)
    kept = office.keeper._records[session.id].proven
    git(copy, "reflog", "expire", "--expire=now", "--all")
    git(copy, "reset", "-q", "--hard", "main")
    await _somebody_goes_on(office.repo)
    work = await _is_seen_again(office, session)
    assert (work.why, work.line) == ("in_main", words.all_in_main(2, "main"))
    assert office.keeper._records[session.id].proven == kept

    _drop_it(office.repo)
    work = await office.until(session, lambda work: work.why == "lost")
    assert (work.state, work.line) == ("needs_you", words.lines_lost(1, "main"))

    # When Git has cleaned the commit away, nobody can tell. That is not the same as being in main.
    for ref in git(copy, "for-each-ref", "--format=%(refname)").splitlines():
        if not ref.startswith("refs/heads/"):
            git(copy, "update-ref", "-d", ref)
    git(copy, "update-ref", "-d", "ORIG_HEAD")
    git(copy, "reflog", "expire", "--expire=now", "--all")
    git(copy, "prune", "--expire=now")
    git(copy, "reset", "-q", "--hard", "main")
    work = await office.until(session, lambda work: work.main is not None and work.main.state == "unclear")
    assert work.line == words.merged_but_unclear("main")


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

    # The files were noted before the message, so there is a way back, and the folder shows nothing of that.
    assert [step.do for step in work.also] == ["go_back"] and [file.name for file in folder.iterdir()] == ["hello.txt"]
    first = next(message for message in await office.desk.runner.db.list_messages(made.id) if message.role == "user")
    await git_work.go_back(str(folder), made.id, first.id)
    assert not list(folder.iterdir())


async def test_a_folder_that_is_too_large_to_be_noted(
    office: Office, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(git_work, "_MOST_KEPT_FILES", 1)
    folder = tmp_path / "films"
    folder.mkdir()
    for name in "ab":
        (folder / name).write_text(name)
    made = await office.desk.runner.db.create_session(
        title="New session", workspace_path=str(folder), agent_id="claude", agent_mode="auto", model_id="default"
    )
    await office.desk.says(made, "write")
    work = await office.settled(made)
    assert (work.why, work.also) == ("changed", []), "what cannot be done is not offered"


async def test_all_of_it_is_there_after_a_restart(office: Office) -> None:
    session = await office.copy()
    await office.writes(session)
    before = await office.settled(session)
    await office.keeper.close()

    put(Path(session.workspace_path), 7, "while nobody was there")
    office.keeper = WorkKeeper(office.desk.runner, Engine(), office.projects)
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
    assert work.next is not None and (work.next.do, work.next.agent) == ("switch", "codex")


async def test_without_the_engine_everything_else_goes_on(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setenv("HYPERGRAVITY_ENGINE", "none")
    keeper = WorkKeeper(desk.runner, Engine(), Projects(desk.runner.db))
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
    # Keep the database and its changing journal outside the project being indexed.
    project = tmp_path / "project"
    project.mkdir()

    async def fill() -> None:
        db = client.app.state.db  # type: ignore[attr-defined]
        for number in range(200):
            made = await db.create_session(
                title=f"Session {number}", workspace_path=str(project), agent_id="claude", agent_mode="agent",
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
async def test_answers_many_side_by_side_and_comes_back_after_an_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = make_repo(tmp_path / "plums")
    engine = Engine()
    try:
        put(repo, 2, "two")
        answers = await asyncio.gather(*(engine.ask("facts", path=str(repo)) for _ in range(6)))
        assert [[file["path"] for file in answer["files"]] for answer in answers] == [["a.txt"]] * 6
        with pytest.raises(EngineProblem):
            await engine.ask("facts", path=str(tmp_path / "nowhere"))

        changes: asyncio.Queue[str] = asyncio.Queue()
        engine.on_change = changes.put_nowait
        await engine.watch([str(repo)])
        process = engine._process
        assert process is not None
        restarting, resume, restored = asyncio.Event(), asyncio.Event(), asyncio.Event()
        watch_again = engine._watch_again

        async def delayed_watch() -> None:
            restarting.set()
            await resume.wait()
            await watch_again()
            restored.set()

        monkeypatch.setattr(engine, "_watch_again", delayed_watch)
        # Kill it with a question registered but still waiting to write.
        sending = asyncio.Event()
        send = process.send

        async def blocked_send(message: dict[str, object]) -> None:
            sending.set()
            await restarting.wait()
            await send(message)

        monkeypatch.setattr(process, "send", blocked_send)
        async with asyncio.timeout(30):
            asking = asyncio.create_task(engine.ask("facts", path=str(repo)))
            await sending.wait()
            process._process.kill()
            assert (await asking)["is_repo"]
            # No watcher could see this edit. Restoring the watch must trigger a fresh look.
            put(repo, 3, "three")
            resume.set()
            await restored.wait()
            assert changes.get_nowait() == str(repo)
            # A later edit still needs a real filesystem notification.
            put(repo, 4, "four")
            assert await changes.get() == str(repo)
    finally:
        await engine.close()


async def test_is_left_alone_when_it_keeps_ending(tmp_path: Path) -> None:
    program = script_program(tmp_path / "hypergravity-engine", f"#!{sys.executable}\nimport sys\nopen({str(tmp_path / 'starts')!r}, 'a').write('x')\nsys.exit('Broken')\n")
    engine = Engine(program)
    for _ in range(4):
        with pytest.raises(EngineGone):
            await engine.ask("facts", path="/")
    assert len((tmp_path / "starts").read_text()) == 3
    await engine.close()


async def test_a_question_does_not_wait_forever(tmp_path: Path) -> None:
    program = script_program(tmp_path / "hypergravity-engine", f"#!{sys.executable}\nimport sys\nfor line in sys.stdin:\n    open({str(tmp_path / 'told')!r}, 'a').write(line)\n")
    # On a busy Mac it takes a while to begin.
    (tmp_path / "told").touch()
    engine = Engine(program)
    with pytest.raises(EngineProblem, match=words.TOOK_TOO_LONG):
        await engine.ask("facts", path="/", limit=0.5)
    for _ in range(500):
        if (tmp_path / "told").read_text().count("\n") == 2:
            break
        await asyncio.sleep(0.01)
    assert '"cancel"' in (tmp_path / "told").read_text().splitlines()[1]
    await engine.close()


async def test_question_needs_an_answer_while_its_text_is_scrubbed(office: Office) -> None:
    session = await office.desk.session("claude")
    question = UserQuestion(
        id="q1", session_id=session.id, tool_call_id="tool", question="Private text?",
        created_at=session.created_at,
    )
    questions = office.desk.runner.questions
    questions.register(question, run_id="r1")
    try:
        office.keeper.hear(session.id, {"type": "question_required", "question": question.model_dump()})
        work = office.keeper.work_for(session)
        assert work.state == "needs_you" and work.why == "question"
        assert work.asks and work.asks.id == question.id
        assert work.next and work.next.do == "answer"
        assert work.line and "Private" not in work.line
    finally:
        questions.cancel_for_session(session.id)
    assert office.keeper.work_for(session).why != "question"
