"""The way of finished work into main, with the real engine and real repositories."""

from __future__ import annotations

import subprocess

import asyncio
import os
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from office import Desk, Office, client, desk, git, make_repo, needs_engine, office, own_surroundings, put  # noqa: F401

from hypergravity_server import git_merge, git_run, git_work, words
from hypergravity_server.engine import Engine
from hypergravity_server.git_run import GitProblem
from hypergravity_server.models import LastRun, SessionSummary, Work
from hypergravity_server.work import Facts
from hypergravity_server.work_checks import WrittenCheck
from hypergravity_server.work_keeper import WorkKeeper
from hypergravity_server.work_steps import StepRefused


def folder_of(session: SessionSummary) -> Path:
    return Path(session.workspace_path)


async def worker(office: Office, title: str = "Rate limits", line: int = 5, *, copy: bool = True) -> SessionSummary:
    """A session that has changed one line."""
    made = await office.copy() if copy else await office.desk.session("claude")
    await office.desk.runner.db.update_session(made.id, title=title)
    session = await now(office, made)
    assert await office.desk.says(session, "hello") == "completed"
    await office.step(session, "edit_file", '{"path": "a.txt"}', lambda: put(folder_of(session), line, title))
    await office.until(session, lambda work: work.next and work.next.do in ("land", "check"))
    return session


async def now(office: Office, session: SessionSummary) -> SessionSummary:
    found = await office.desk.runner.db.get_session(session.id)
    assert found is not None
    return found


async def ends(office: Office, session: SessionSummary, seconds: float = 60) -> Work:
    """The state after it has landed, or has not."""
    return await office.until(session, lambda work: work.landing is None and "looking" not in work.model_dump_json(), seconds)


async def lands(office: Office, session: SessionSummary, **more: Any) -> Work:
    await office.do(session, "land", **more)
    return await ends(office, session)


def commits_on(folder: Path, branch: str = "main") -> list[str]:
    # A merge and its parents can share the same one-second timestamp.
    return git(folder, "log", "--topo-order", "--format=%s", branch).splitlines()


@pytest.mark.parametrize("edit", ["branch", "files", None])
async def test_waiting_for_a_confirmed_merge(office: Office, edit: str | None) -> None:
    session = await worker(office)
    facts = await office.keeper.look(session.id)
    assert facts and facts.tree and facts.target_tip
    confirmed = facts.tip, facts.tree, facts.target, facts.target_tip
    if edit == "branch":
        git(office.repo, "commit", "-q", "--allow-empty", "-m", "New main")
    elif edit:
        put(folder_of(session), 5, "Later work")
    before = git(office.repo, "rev-parse", "HEAD")
    tree = git(office.repo, "rev-parse", "HEAD^{tree}")
    await office.keeper.lander.start(session, "My work", confirmed=confirmed)
    work = await ends(office, session)
    if edit:
        assert git(office.repo, "rev-parse", "HEAD") == before
        assert work.why != "in_main"
    else:
        assert work.why == "in_main" and "Rate limits" in (office.repo / "a.txt").read_text()
        git(office.repo, "revert", "--no-edit", "-m", "1", "HEAD")
        assert git(office.repo, "rev-parse", "HEAD^{tree}") == tree
        assert git(office.repo, "status", "--porcelain") == ""


async def test_into_main_and_out_of_its_copy(office: Office) -> None:
    session = await worker(office)
    folder = folder_of(session)
    (folder / "new.txt").write_text("one\ntwo\n")
    (office.repo / "build").mkdir()
    (office.repo / "b.txt").write_text("a person writes here\n")
    office.desk.seen.events.clear()
    work = await lands(office, session, message="Limit the rate\n\nTen in a minute.")
    assert (work.state, work.why, work.line) == ("done", "in_main", words.all_in_main(3, "main"))
    assert work.main is not None and (work.main.state, work.main.missing) == ("in_main", 0) and work.main.at
    assert [work.next and (work.next.do, work.next.quiet), work.also] == [("clean_up", True), []]
    assert (office.repo / "a.txt").read_text() == (folder / "a.txt").read_text() and (office.repo / "new.txt").exists()
    # Nothing else in the folder of main was touched, and it stands in no merge.
    assert (office.repo / "b.txt").read_text() == "a person writes here\n"
    assert git(office.repo, "status", "--porcelain") == "M b.txt"
    branch = git(folder, "symbolic-ref", "--short", "HEAD")
    assert commits_on(office.repo) == [f"Merge branch '{branch}'", "Limit the rate", "First"]
    await office.heard("in_main")
    told = [event["work"]["landing"] for event in office.desk.seen.events if event["type"] == "work_updated"]
    assert {landing["step"] for landing in told if landing} <= {"compare", "commit", "merge", "prove"}
    assert any(told) and told[-1] is None and all(landing["line"] for landing in told if landing)

    # Its copy goes, and everything that is known about the work stays.
    (folder / ".gitignore").write_text("build/\n")
    await office.do(session, "clean_up")
    gone = await now(office, session)
    assert not folder.exists() and gone.workspace_path == gone.copy_of == str(office.repo) and not gone.is_in_copy
    assert git(office.repo, "branch", "--format=%(refname:short)") == "main"
    after = await office.work(gone)
    assert (after.state, after.why, after.line, after.next) == ("done", "in_main", work.line, None)
    # What a person changes in that folder is not its work.
    assert office.keeper.is_own(gone, "b.txt") is False

    # A new message gets a new copy, where the agent finds its conversation again.
    assert await office.desk.says(gone, "hello") == "completed"
    again = await now(office, session)
    assert again.workspace_path == str(folder) and folder.exists() and again.is_in_copy
    assert (folder / "new.txt").exists() and git(folder, "symbolic-ref", "--short", "HEAD") == "hyg/rate-limits"
    assert (await office.settled(again)).why == "answered"


async def test_landing_waits_for_commits_on_the_configured_remote(office: Office) -> None:
    root = office.repo
    other = root.parent / "Zweite Höhe"
    git(root, "clone", "-q", str(root), str(other))
    git(root, "remote", "add", "origin", str(root))
    git(root, "remote", "add", "second", str(other))
    git(root, "config", "branch.main.remote", "second")
    git(root, "config", "branch.main.merge", "refs/heads/main")
    session = await worker(office)
    (other / "Über mir").write_text("new\n")
    git(other, "add", ".")
    git(other, "-c", "user.name=Sam", "-c", "user.email=sam@example.com", "commit", "-qm", "Ahead")
    work = await lands(office, session)
    assert work.why == "not_landed"
    assert work.line == words.not_landed("main", words.UPDATE_FROM_REMOTE)
    assert commits_on(root) == ["First"]
    assert "Rate limits" in (folder_of(session) / "a.txt").read_text()

    git(root, "merge", "--ff-only", "second/main")
    assert (await lands(office, session)).why == "in_main"
    assert (root / "Über mir").read_text() == "new\n"
    assert "Rate limits" in (root / "a.txt").read_text()


async def test_failed_fetch_leaves_work_waiting(office: Office) -> None:
    session = await worker(office)
    git(office.repo, "remote", "add", "origin", str(office.repo.parent / "absent"))
    work = await lands(office, session)
    assert work.line == words.not_landed("main", words.FETCH_FAILED)
    assert commits_on(office.repo) == ["First"]
    assert "Rate limits" in (folder_of(session) / "a.txt").read_text()


async def test_takes_in_what_is_new_and_checks_again(office: Office) -> None:
    session = await worker(office)
    folder = folder_of(session)
    await office.keeper.checker.choose(session, [WrittenCheck(command="grep -q 'by hand' a.txt")])
    put(office.repo, 18, "by hand")
    git(office.repo, "commit", "-qam", "By hand")
    # Without the new commit the check would fail.
    work = await office.until(session, lambda work: work.main and work.main.behind == 1)
    assert work.next is not None and work.next.do == "check"
    office.desk.seen.events.clear()
    work = await lands(office, session)
    assert (work.why, work.checks and work.checks.state) == ("in_main", "passed"), work
    steps = [event["work"]["landing"] for event in office.desk.seen.events if event["type"] == "work_updated"]
    assert "check" in {step["step"] for step in steps if step}
    lines = (office.repo / "a.txt").read_text().splitlines()
    assert (lines[4], lines[17]) == ("Rate limits", "by hand") and git(office.repo, "status", "--porcelain") == ""
    assert git(folder, "log", "-1", "--format=%s").startswith("Merge branch 'main' into hyg/")


async def test_main_stays_untouched_when_a_check_fails(office: Office) -> None:
    session = await worker(office)
    await office.keeper.checker.choose(session, [WrittenCheck(command="grep -q never a.txt")])
    before = git(office.repo, "rev-parse", "main")
    work = await lands(office, session)
    assert (work.state, work.why, work.line) == ("needs_you", "checks_failed", words.check_failed("grep -q never a.txt", 0))
    assert git(office.repo, "rev-parse", "main") == before


async def test_a_clash_stops_it(office: Office) -> None:
    session = await worker(office)
    put(office.repo, 5, "theirs")
    git(office.repo, "commit", "-qam", "Theirs")
    before = git(office.repo, "rev-parse", "main")
    # The app has not heard of the new commit yet.
    office.keeper.live(session.id).is_stale = False
    await office.keeper.lander.start(session, None)
    work = await ends(office, session)
    assert (work.state, work.why) == ("needs_you", "clash") and git(office.repo, "rev-parse", "main") == before


async def test_open_changes_in_the_folder_of_main(office: Office) -> None:
    session = await worker(office)
    put(office.repo, 12, "not committed")
    (office.repo / "b.txt").write_text("something else\n")
    before = git(office.repo, "rev-parse", "main")
    work = await lands(office, session)
    assert (work.state, work.why) == ("needs_you", "not_landed")
    assert work.line == words.not_landed("main", words.open_changes_in(["a.txt"]))
    assert work.next is not None and (work.next.do, work.next.title) == ("land", words.TRY_AGAIN)
    assert git(office.repo, "rev-parse", "main") == before and "not committed" in (office.repo / "a.txt").read_text()
    # It says so until it is tried again, also after another look.
    await office.keeper.look(session.id)
    assert (await office.settled(session)).why == "not_landed"
    git(office.repo, "commit", "-qm", "Now it is", "a.txt")
    work = await lands(office, session)
    assert work.why == "in_main" and "not committed" in (office.repo / "a.txt").read_text()


async def test_main_in_the_middle_of_a_merge(office: Office) -> None:
    session = await worker(office)
    git(office.repo, "switch", "-qc", "other")
    (office.repo / "c.txt").write_text("c\n")
    git(office.repo, "add", "-A")
    git(office.repo, "commit", "-qm", "Other")
    git(office.repo, "switch", "-q", "main")
    git(office.repo, "merge", "-q", "--no-commit", "--no-ff", "other")
    work = await lands(office, session)
    assert work.line == words.not_landed("main", words.IN_THE_MIDDLE)
    git(office.repo, "merge", "--abort")
    # Without a folder on main, only the branch moves.
    git(office.repo, "switch", "-q", "other")
    work = await lands(office, session)
    assert work.why == "in_main" and commits_on(office.repo)[1] == "Rate limits"
    assert git(office.repo, "status", "--porcelain") == "" and "Rate limits" not in (office.repo / "a.txt").read_text()


async def test_restart_reports_queued_work(office: Office) -> None:
    session = await office.copy()
    session.last_run = LastRun(outcome="completed", ended_at=session.updated_at)
    record = office.keeper.record_of(session.id)
    assert record is not None
    record.facts = Facts(files=1, target="main", branch="feature", open_files=1)
    await office.keeper.save(session.id)
    # Nothing can run yet. Read exactly what a new helper would see.
    await office.keeper.lander.start(session, None)
    await office.keeper.close()
    office.keeper = WorkKeeper(office.desk.runner, Engine(), office.projects)
    await office.keeper.start()
    work = office.keeper.work_for(session)
    assert work.why == "not_landed" and "interrupted" in work.line and not work.seen
    assert work.next and work.next.do == "land"
    await office.keeper.lander.start(session, None)
    await office.keeper.lander.stop(session.id)
    assert office.keeper.work_for(session).why == "no_checks"


async def test_restart_after_the_merge(office: Office) -> None:
    session = await worker(office)
    assert (await lands(office, session)).why == "in_main"
    record = office.keeper.record_of(session.id)
    assert record is not None
    record.landing_pending = True  # As it is when the helper ends between the merge and the note about it.
    await office.keeper.save(session.id)
    assert (await office.work(session)).why == "in_main"
    await office.keeper.look(session.id)
    await office.until(session, lambda work: work.why == "in_main" and not record.landing_pending)


async def test_main_keeps_an_ignored_file(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    copy = Path(await git_work.make_copy(str(repo), "ignore"))
    for place, line in [(repo, "private notes"), (copy, "new default")]:
        (place / "build").mkdir()
        (place / "build" / "notes").write_text(line)
    git(copy, "add", "-f", "build/notes")
    git(copy, "commit", "-qm", "Add defaults")
    before = git(repo, "rev-parse", "main")
    with pytest.raises(git_merge.InTheWay) as thrown:
        await git_merge.put_into(str(copy), "main", before)
    assert thrown.value.files == ["build/notes"]
    assert (repo / "build" / "notes").read_text() == "private notes"
    assert git(repo, "rev-parse", "main") == before


async def test_a_refusal_is_about_the_files_as_they_are_now(office: Office) -> None:
    session = await worker(office)
    folder = folder_of(session)
    await office.keeper.checker.choose(session, [WrittenCheck(command="test ! -e broken")])
    for _ in range(2):
        (folder / "broken").touch()
        await office.until(session, lambda work: work.why == "unchecked")
        await office.do(session, "check")
        await office.until(session, lambda work: work.why == "checks_failed")
        with pytest.raises(StepRefused):
            await office.do(session, "land")
        # Nobody has seen yet that it is right again.
        (folder / "broken").unlink()
        assert (await office.work(session)).why == "checks_failed"
        await office.do(session, "land")
        assert (await ends(office, session)).why == "in_main"
        put(folder, 9, "More")


async def test_what_only_capitals_tell_apart_is_not_merged(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    copy = Path(await git_work.make_copy(str(repo), "capitals"))
    for place, name in ((copy, "ReadMe.md"), (repo, "README.md")):
        (place / name).write_text(f"{name}\n")
        git(place, "add", "-A")
        git(place, "commit", "-qm", f"Add {name}")
    git(copy, "config", "core.ignoreCase", "true")
    before = git(repo, "rev-parse", "main")
    for way in (git_merge.take_in(str(copy), "main"), git_merge.put_into(str(copy), "main", before)):
        with pytest.raises(git_merge.SameName) as thrown:
            await way
        assert thrown.value.files == ["README.md", "ReadMe.md"]
    assert git(repo, "rev-parse", "main") == before and (repo / "README.md").read_text() == "README.md\n"
    # On a disk that has room for both, they are two files.
    git(copy, "config", "core.ignoreCase", "false")
    assert len(git(repo, "ls-tree", "--name-only", await git_merge.join(str(copy), before, git(copy, "rev-parse", "HEAD"), "Both")).splitlines()) == 5


@pytest.mark.parametrize("what", ["cherry-pick", "revert"])
async def test_main_in_the_middle_of_something_else(tmp_path: Path, what: str) -> None:
    repo = make_repo(tmp_path / "repo")
    copy = Path(await git_work.make_copy(str(repo), "middle"))
    (copy / "notes.txt").write_text("one\ntwo\n")
    git(copy, "add", "-A")
    git(copy, "commit", "-qm", "Add notes")
    for text in ("first", "second"):
        put(repo, 5, text)
        git(repo, "commit", "-qam", text)
    clash = await git_run.run(["git", what, "--no-commit" if what == "revert" else "-x", "HEAD~1"], repo)
    assert clash[0] != 0
    # It has the beginning of what would come, and still belongs to somebody.
    (repo / "notes.txt").write_text("one\n")
    before = git(repo, "rev-parse", "main")
    with pytest.raises(git_merge.Busy):
        await git_merge.put_into(str(copy), "main", before)
    assert git(repo, "rev-parse", "main") == before and (repo / "notes.txt").read_text() == "one\n"


async def test_what_did_not_work_touches_nothing_of_others(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Git ends before it begins, for a reason that nobody knows."""
    repo = make_repo(tmp_path / "repo")
    copy = Path(await git_work.make_copy(str(repo), "others"))
    (copy / "notes.txt").write_text("one\ntwo\n")
    git(copy, "rm", "-q", "b.txt")
    git(copy, "add", "-A")
    git(copy, "commit", "-qm", "Add notes")
    (repo / "notes.txt").write_text("one\n")
    real = git_run.run

    async def fails(command: list[str], *args: Any, **more: Any) -> tuple[int, str, str]:
        return (1, "", "fatal: something else") if "merge" in command else await real(command, *args, **more)

    monkeypatch.setattr(git_merge, "run", fails)
    with pytest.raises(GitProblem):
        await git_merge.put_into(str(copy), "main", git(repo, "rev-parse", "main"))
    assert (repo / "notes.txt").read_text() == "one\n" and (repo / "b.txt").exists()


async def test_commit_between_comparison_and_merge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = make_repo(tmp_path / "repo")
    copy = Path(await git_work.make_copy(str(repo), "change"))
    before = git(repo, "rev-parse", "main")
    put(copy, 3, "checked")
    git(copy, "commit", "-qam", "Ready")
    checked = git(copy, "rev-parse", "HEAD")
    join = git_merge.join

    async def commit_first(folder: str, ours: str, theirs: str, message: str) -> str:
        put(copy, 5, "unchecked")
        git(copy, "commit", "-qam", "Later")
        return await join(folder, ours, theirs, message)

    monkeypatch.setattr(git_merge, "join", commit_first)
    await git_merge.put_into(str(copy), "main", before)
    assert git(repo, "rev-parse", "HEAD^2") == checked
    assert "unchecked" not in (repo / "a.txt").read_text()
    assert "unchecked" in (copy / "a.txt").read_text()


async def test_main_keeps_moving(office: Office, monkeypatch: pytest.MonkeyPatch) -> None:
    session = await worker(office)
    real, moves = git_merge.put_into, [2]

    async def someone_is_quicker(root: str, branch: str, tip: str, checked: str) -> None:
        if moves[0]:
            moves[0] -= 1
            git(office.repo, "commit", "-q", "--allow-empty", "-m", "Quicker")
        await real(root, branch, tip, checked)

    monkeypatch.setattr(git_merge, "put_into", someone_is_quicker)
    assert (await lands(office, session)).why == "in_main"
    assert commits_on(office.repo).count("Quicker") == 2

    other = await worker(office, "Router", 10)
    moves[0] = 99
    work = await lands(office, other)
    assert work.line == words.not_landed("main", words.kept_moving("main")) and "Router" not in (office.repo / "a.txt").read_text()


async def test_one_after_the_other(office: Office) -> None:
    first, second, third = [await worker(office, title, line) for title, line in (("One", 2), ("Two", 10), ("Three", 18))]
    await office.keeper.checker.choose(first, [WrittenCheck(command="sleep 1")])
    for session in (first, second, third):
        await office.until(session, lambda work: work.next and work.next.do == "check")
        await office.do(session, "land")
    works = [await office.work(session) for session in (first, second, third)]
    assert [work.landing and work.landing.place for work in works] == [1, 2, 3]
    assert [(work.state, work.why) for work in works] == [("working", "landing"), ("working", "waiting"), ("working", "waiting")]
    assert [work.line for work in works[1:]] == [words.waits_for("One"), words.waits_for("Two")]
    # The one in the middle changes its mind. The other one moves up.
    await office.do(second, "stop")
    assert (await office.settled(second)).why == "unchecked"
    assert (await office.work(third)).line == words.waits_for("One")
    assert [(await ends(office, session)).why for session in (first, third)] == ["in_main", "in_main"]
    lines = (office.repo / "a.txt").read_text().splitlines()
    assert (lines[1], lines[9], lines[17]) == ("One", "line 10", "Three")


async def test_stops_before_the_merge(office: Office) -> None:
    session = await worker(office)
    await office.keeper.checker.choose(session, [WrittenCheck(command="sleep 30")])
    await office.until(session, lambda work: work.next and work.next.do == "check")
    for how in ("stop", "message"):
        await office.do(session, "land")
        await office.until(session, lambda work: work.landing and work.landing.step == "check" and work.line == words.runs_checks("sleep 30", 0))
        if how == "stop":
            await office.do(session, "stop")
        else:
            # Whoever says something new does not want the old state in main.
            await office.desk.runner.handle_user_message(session.id, "hello")
            assert await office.desk.done(session) == "completed"
        work = await office.settled(session)
        assert work.landing is None and work.why in ("unchecked", "answered") and commits_on(office.repo) == ["First"], how


async def test_says_when_lines_do_not_arrive(office: Office, monkeypatch: pytest.MonkeyPatch) -> None:
    session = await worker(office)

    async def loses(folder: str, ours: str, theirs: str, message: str) -> str:
        """As if someone had sorted out a clash by dropping one side."""
        return git(Path(folder), "commit-tree", f"{ours}^{{tree}}", "-p", ours, "-p", theirs, "-m", message)

    monkeypatch.setattr(git_merge, "join", loses)
    work = await lands(office, session)
    assert (work.state, work.why, work.line) == ("needs_you", "lost", words.lines_lost(1, "main"))
    assert work.next is not None and work.next.do == "show_lost" and work.main is not None and work.main.piece
    # Its copy has the only version of them now.
    with pytest.raises(StepRefused):
        await office.do(session, "clean_up")
    assert folder_of(session).exists()


async def test_a_file_with_keys_stays_out(office: Office) -> None:
    session = await worker(office)
    (folder_of(session) / ".env").write_text("KEY=1\n")
    work = await lands(office, session)
    assert work.line == words.not_landed("main", words.may_hold_secrets(".env")) and commits_on(office.repo) == ["First"]
    # Ignored by Git it does not matter for the merge, but it would be gone with the copy.
    (folder_of(session) / ".gitignore").write_text("build/\n.env\n")
    line = (await lands(office, session)).line
    await office.do(session, "clean_up")
    assert not folder_of(session).exists() and (Path(os.environ["HYPERGRAVITY_TRASH"]) / folder_of(session).name / ".env").exists()
    work = await office.work(session)
    assert (work.state, work.why, work.line, work.next) == ("done", "in_main", words.and_in_trash(line), None)


async def test_once_in_main_it_stays_there(office: Office) -> None:
    first, second = await worker(office), await worker(office, "Router", 5)
    (folder_of(first) / "new.txt").write_text("one\ntwo\nthree\n")
    assert (await lands(office, first)).line == words.all_in_main(4, "main")
    # The other session brings both wishes into one line, and a commit takes a line out without saying why.
    await office.until(second, lambda work: work.why == "clash")
    git(folder_of(second), "commit", "-qam", "Router")
    git(folder_of(second), "merge", "-q", "--no-commit", "-X", "ours", "main")
    put(folder_of(second), 5, "Rate limits and the router")
    git(folder_of(second), "commit", "-qam", "Bring both together")
    await office.until(second, lambda work: work.why != "clash")
    (office.repo / "new.txt").write_text("one\nthree\n")
    git(office.repo, "commit", "-qam", "wip")

    async def of_first() -> Work:
        await office.keeper.look(first.id)
        return await office.settled(first)

    assert (await lands(office, second)).why == "in_main"
    work = await of_first()
    assert (work.state, work.why, work.line) == ("done", "in_main", words.in_main_and_changed(4, 2, "main"))

    # Taking it back as a whole is something else.
    before = git(office.repo, "rev-parse", "HEAD")
    put(office.repo, 5, "line 5")
    git(office.repo, "rm", "-q", "new.txt")
    git(office.repo, "commit", "-qam", 'Revert "Rate limits"')
    work = await of_first()
    assert (work.state, work.why) == ("needs_you", "lost") and work.next and work.next.do == "show_lost"
    git(office.repo, "reset", "-q", "--hard", before)
    assert (await of_first()).why == "in_main"

    # A history without the merge is put in the place of main.
    git(office.repo, "reset", "-q", "--hard", git(office.repo, "log", "--format=%H", "--reverse").splitlines()[0])
    work = await of_first()
    assert (work.state, work.why, work.line) == ("needs_you", "lost", words.lines_lost(4, "main"))
    assert work.next and (work.next.do, [step.do for step in work.also]) == ("land", ["show_lost"])
    assert (await lands(office, first)).line == words.all_in_main(4, "main")


async def test_from_a_shared_folder_on_a_branch(office: Office) -> None:
    git(office.repo, "switch", "-qc", "feature")
    session = await worker(office, copy=False)
    (office.repo / "b.txt").write_text("by hand\n")
    work = await lands(office, session)
    assert (work.state, work.why, work.next) == ("done", "in_main", None)
    # Only its own file was committed, and main has it without anybody being there.
    assert git(office.repo, "status", "--porcelain") == "M b.txt"
    assert "Rate limits" in git(office.repo, "show", "main:a.txt")


async def test_without_an_agreement_nothing_moves(office: Office) -> None:
    """Straight through the functions, for what cannot happen from an app."""
    session = await worker(office)
    folder = folder_of(session)
    git(folder, "commit", "-qam", "Rate limits")
    tip = git(office.repo, "rev-parse", "main")
    with pytest.raises(git_merge.Moved):
        await git_merge.put_into(str(folder), "main", git(folder, "rev-parse", "HEAD"))
    put(office.repo, 5, "theirs")
    git(office.repo, "commit", "-qam", "Theirs")
    with pytest.raises(git_merge.Clash) as clash:
        await git_merge.put_into(str(folder), "main", git(office.repo, "rev-parse", "main"))
    assert clash.value.files == ["a.txt"]
    with pytest.raises(git_merge.Clash):
        await git_merge.take_in(str(folder), "main")
    assert git(folder, "status", "--porcelain") == "" == git(office.repo, "status", "--porcelain")
    # Someone rebases main in its folder. Git says "detached" there, and moving main would confuse it.
    git(office.repo, "switch", "-qc", "base", tip)
    put(office.repo, 5, "base")
    git(office.repo, "commit", "-qam", "Base")
    git(office.repo, "switch", "-q", "main")
    with pytest.raises(Exception, match="rebase"):
        git(office.repo, "rebase", "-q", "base")
    git(folder, "reset", "-q", "--hard", "main")
    put(folder, 12, "twelve")
    git(folder, "commit", "-qam", "Twelve")
    with pytest.raises(git_merge.Busy):
        await git_merge.put_into(str(folder), "main", git(folder, "rev-parse", "main"))
    git(folder, "switch", "-q", "--detach")
    with pytest.raises(GitProblem, match="on a branch"):
        await git_merge.put_into(str(folder), "main", git(folder, "rev-parse", "main"))


async def test_a_copy_that_was_never_taken_away_is_not_made_again(office: Office) -> None:
    session = await office.copy()
    assert (await office.keeper.lander.made_ready(session)).workspace_path == session.workspace_path
    # Its first branch is still there, since what it held was merged in another way.
    git(office.repo, "worktree", "remove", session.workspace_path)
    folder = await git_work.make_copy(str(office.repo), session.id)
    assert folder == session.workspace_path and git(Path(folder), "symbolic-ref", "--short", "HEAD") == f"hyg/{session.id[:6]}-2"
    await git_work.name_copy(folder, session.id, "Rate limits")
    assert git(Path(folder), "symbolic-ref", "--short", "HEAD") == "hyg/rate-limits"


@needs_engine
def test_the_routes(client: TestClient, tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "plums")
    session = client.post("/api/sessions", json={"workspace_path": str(repo), "own_copy": True}).json()
    place = f"/api/sessions/{session['id']}"
    for path in ("land", "clean-up"):
        answer = client.post(f"{place}/{path}", json={})
        assert answer.status_code == 409 and answer.json()["work"]["state"] == "done"
    assert client.delete(f"{place}/land").json()["why"] == "new"


async def test_nothing_else_is_said_before_the_clash(office: Office) -> None:
    session = await worker(office)
    put(office.repo, 5, "Written by hand")
    git(office.repo, "commit", "-qam", "By hand")
    events = office.desk.seen.events
    events.clear()
    await office.do(session, "land")
    await office.heard("clash")
    said = [event["work"]["why"] for event in events if event["type"] == "work_updated"]
    # The commit by hand may still be told while the merge begins. What counts is what comes after that.
    said = said[said.index("landing"):]
    assert said[-1] == "clash" and set(said) == {"landing", "clash"}


async def _batch_worker(office: Office, title: str, line: int, *, prompt: str = "hello") -> SessionSummary:
    made = await office.copy()
    await office.desk.runner.db.update_session(made.id, title=title)
    session = await now(office, made)
    assert await office.desk.says(session, prompt) == "completed"
    await office.step(session, "edit_file", '{"path": "a.txt"}', lambda: put(folder_of(session), line, title))
    await office.until(session, lambda work: work.next and work.next.do in ("land", "check"))
    return session


async def _spec_for(office: Office, session: SessionSummary) -> dict[str, str]:
    await office.keeper.look(session.id)
    record = office.keeper.record_of(session.id)
    assert record is not None and record.facts is not None and record.facts.tip and record.facts.tree
    return {"id": session.id, "tip": record.facts.tip, "tree": record.facts.tree}


async def _wait_batch_idle(office: Office, batch_id: str, seconds: float = 240 if sys.platform == "win32" else 60) -> dict[str, Any]:
    import time

    end = time.monotonic() + seconds
    while time.monotonic() < end:
        row = await office.desk.runner.db.get_merge_batch(batch_id)
        if row is not None and row["state"] != "running":
            return row
        await asyncio.sleep(0.02)
    raise AssertionError(f"Batch {batch_id} stayed running")


async def _looked_picture(office: Office) -> Any:
    import time

    end = time.monotonic() + 60
    while time.monotonic() < end:
        picture = await office.keeper.projects.picture(str(office.repo))
        if not picture.is_looking:
            return picture
        await asyncio.sleep(0.05)
    raise AssertionError("Project stayed looking")


async def test_batch_validation_and_eligible_excludes_unchecked(office: Office) -> None:
    from hypergravity_server.work_landing import BatchConflict

    no_checks = await _batch_worker(office, "No checks", 2)
    spec_none = await _spec_for(office, no_checks)
    picture = await _looked_picture(office)
    assert [(e.session_id, e.why) for e in picture.merge_queue.eligible] == [(no_checks.id, "no_checks")]

    # Empty batch and bad target reject atomically without writing merge_batches.
    with pytest.raises(BatchConflict) as empty_exc:
        await office.keeper.lander.start_batch(str(office.repo), "main", [])
    assert [e.session_id for e in empty_exc.value.eligible] == [no_checks.id]
    with pytest.raises(BatchConflict) as target_exc:
        await office.keeper.lander.start_batch(str(office.repo), "develop", [spec_none])
    assert no_checks.id in target_exc.value.reasons
    assert await office.desk.runner.db.load_merge_batches(str(office.repo)) == []

    # Duplicate IDs and stale tip/tree reject the entire batch.
    with pytest.raises(BatchConflict):
        await office.keeper.lander.start_batch(str(office.repo), "main", [spec_none, spec_none])
    with pytest.raises(BatchConflict) as stale_exc:
        await office.keeper.lander.start_batch(
            str(office.repo), "main", [{**spec_none, "tip": "0" * 40}]
        )
    assert no_checks.id in stale_exc.value.reasons

    # Once checks are chosen, an unchecked session is excluded while a checked one is eligible.
    await office.keeper.checker.choose(no_checks, [WrittenCheck(command="true")])
    checked = await _batch_worker(office, "Checked", 10)
    await office.do(checked, "check")
    await office.until(checked, lambda work: work.why == "checked")
    await office.until(no_checks, lambda work: work.why == "unchecked")
    spec_unchecked = await _spec_for(office, no_checks)
    spec_checked = await _spec_for(office, checked)
    picture = await _looked_picture(office)
    assert [(e.session_id, e.why) for e in picture.merge_queue.eligible] == [(checked.id, "checked")]

    before = git(office.repo, "rev-parse", "main")
    with pytest.raises(BatchConflict) as mixed_exc:
        await office.keeper.lander.start_batch(str(office.repo), "main", [spec_checked, spec_unchecked])
    assert no_checks.id in mixed_exc.value.reasons
    assert [e.session_id for e in mixed_exc.value.eligible] == [checked.id]
    assert git(office.repo, "rev-parse", "main") == before
    assert await office.desk.runner.db.load_merge_batches(str(office.repo)) == []


async def test_batch_persists_cancel_finishing_and_restart(office: Office, monkeypatch: pytest.MonkeyPatch) -> None:
    import json

    first, second, third = [
        await _batch_worker(office, title, line)
        for title, line in (("One", 2), ("Two", 10), ("Three", 18))
    ]
    specs = [await _spec_for(office, s) for s in (first, second, third)]
    entered_merge = asyncio.Event()
    release_merge = asyncio.Event()
    real_put = git_merge.put_into

    async def pause_first(root: str, branch: str, tip: str, checked: str, **kwargs: Any) -> str:
        if not entered_merge.is_set():
            entered_merge.set()
            await release_merge.wait()
        return await real_put(root, branch, tip, checked, **kwargs)

    monkeypatch.setattr(git_merge, "put_into", pause_first)
    started = await office.keeper.lander.start_batch(str(office.repo), "main", specs, auto_resolve=True)
    batch_id = started["batch_id"]
    assert started["queued"] == [first.id, second.id, third.id]
    await asyncio.wait_for(entered_merge.wait(), timeout=20)
    row = await office.desk.runner.db.get_merge_batch(batch_id)
    assert row is not None and row["state"] == "running" and bool(row["auto_resolve"]) is True

    result = await office.keeper.lander.cancel_batch(str(office.repo), batch_id)
    assert result["finishing"] == [first.id]
    assert set(result["cancelled"]) == {second.id, third.id}
    release_merge.set()
    await ends(office, first)
    done_row = await office.desk.runner.db.get_merge_batch(batch_id)
    assert done_row is not None and done_row["state"] == "cancelled"
    items = {item["session_id"]: item for item in json.loads(done_row["queue_json"])["items"]}
    assert items[first.id]["state"] == "landed"
    assert items[second.id]["state"] == "cancelled"
    assert items[third.id]["state"] == "cancelled"

    # Restart halts interrupted resolving and waiting batches, persists halted state,
    # clears stale resolving_clash flags, and ignores older running rows behind newer terminal rows.
    rec_second = office.keeper.record_of(second.id)
    assert rec_second is not None
    rec_second.resolving_clash = True
    rec_second.batch_id = "res1"
    await office.keeper.save(second.id)
    await office.desk.runner.db.save_merge_batch(
        "res1",
        str(office.repo),
        "main",
        True,
        "running",
        json.dumps(
            {
                "reason": None,
                "items": [
                    {
                        "session_id": second.id,
                        "title": "Two",
                        "state": "resolving",
                        "step": "resolve",
                        "line": words.resolving_clash(1),
                        "resolve_round": 1,
                    }
                ],
            }
        ),
        updated_at="2096-12-26T09:00:00Z",
    )
    restarted = WorkKeeper(office.desk.runner, Engine(), office.projects)
    await restarted.start()
    try:
        queue = await restarted.lander.queue_picture(str(office.repo), target="main")
        assert queue.batch_id == "res1" and queue.state == "halted"
        assert queue.reason == words.LANDING_INTERRUPTED
        assert [(i.session_id, i.step, i.resolve_round) for i in queue.items] == [(second.id, "resolve", 1)]
        saved_res = await office.desk.runner.db.get_merge_batch("res1")
        assert saved_res is not None and saved_res["state"] == "halted"
        assert json.loads(saved_res["queue_json"])["reason"] == words.LANDING_INTERRUPTED
        restarted_rec = restarted.record_of(second.id)
        assert restarted_rec is not None and restarted_rec.resolving_clash is False and restarted_rec.batch_id is None
        cancelled = await restarted.lander.cancel_batch(str(office.repo), "res1")
        assert cancelled == {"cancelled": [], "finishing": []}
    finally:
        await restarted.close()
        office.desk.runner.keeper = office.keeper

    # Waiting-only batch transitions to halted and persists halted state after restart.
    await office.desk.runner.db.save_merge_batch(
        "wait1",
        str(office.repo),
        "main",
        True,
        "running",
        json.dumps({"reason": None, "items": [{"session_id": third.id, "title": "Three", "state": "waiting"}]}),
        updated_at="2096-12-26T09:01:00Z",
    )
    restarted2 = WorkKeeper(office.desk.runner, Engine(), office.projects)
    await restarted2.start()
    try:
        queue2 = await restarted2.lander.queue_picture(str(office.repo), target="main")
        assert queue2.batch_id == "wait1" and queue2.state == "halted"
        assert queue2.reason == words.LANDING_INTERRUPTED
        saved_wait = await office.desk.runner.db.get_merge_batch("wait1")
        assert saved_wait is not None and saved_wait["state"] == "halted"
    finally:
        await restarted2.close()
        office.desk.runner.keeper = office.keeper

    # Older stale running row behind a newer done row is not restored.
    await office.desk.runner.db.save_merge_batch(
        "done_new",
        str(office.repo),
        "main",
        True,
        "done",
        json.dumps({"reason": None, "items": []}),
        updated_at="2096-12-26T10:00:00Z",
    )
    restarted3 = WorkKeeper(office.desk.runner, Engine(), office.projects)
    await restarted3.start()
    try:
        queue3 = await restarted3.lander.queue_picture(str(office.repo), target="main")
        assert queue3.batch_id is None and queue3.state is None
    finally:
        await restarted3.close()
        office.desk.runner.keeper = office.keeper


async def test_batch_auto_resolve_detaches_releases_turn_scrubs_goals_and_reenqueues(
    office: Office, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    env_secret = "zebrafish_quartz_lantern_42"
    api_secret = "sk-1234567890abcdef123456"
    (office.repo / ".env").write_text(f"APP_TOKEN={env_secret}\n")
    (office.repo / ".gitignore").write_text("build/\n.env\n")
    git(office.repo, "add", ".gitignore")
    git(office.repo, "commit", "-qm", "Ignore env")

    first = await _batch_worker(office, "Rate limits", 5, prompt=f"Cap each IP with {env_secret} and API_KEY={api_secret}")
    second = await _batch_worker(office, "Router", 5, prompt="Add route metrics")
    third = await _batch_worker(office, "CSV export", 18, prompt="Export CSV rows")
    # Clear in-memory nets so goal scrubbing must call nets.begin() first.
    office.desk.runner.nets._of.clear()
    specs = [await _spec_for(office, s) for s in (first, second, third)]

    fix_entered = asyncio.Event()
    fix_release = asyncio.Event()
    third_release = asyncio.Event()
    seen_goals: list[str] = []
    fix_errors: list[BaseException] = []
    batch_id_holder: list[str] = []
    real_go = office.keeper.lander._go

    async def gate_third_go(project: str, entry: Any, message: str) -> None:
        # Hold third outside _turns[project] until fake_fix checks that second released the lock.
        if entry.session_id == third.id and not third_release.is_set():
            await third_release.wait()
        await real_go(project, entry, message)

    async def fake_fix(session: SessionSummary, goals: Any = None) -> None:
        import re

        try:
            assert session.id == second.id
            assert office.keeper.lander._entry(second.id) is None
            assert office.keeper.live(second.id).landing is None
            assert office.keeper.lander._turns[str(office.repo)].locked() is False
            rec = office.keeper.record_of(second.id)
            assert rec is not None and rec.resolving_clash is True and rec.resolve_round == 1
            row = await office.desk.runner.db.get_merge_batch(batch_id_holder[0])
            assert row is not None and row["state"] == "running"
            stored = {item["session_id"]: item for item in json.loads(row["queue_json"])["items"]}
            assert stored[second.id]["state"] == "resolving" and stored[second.id]["resolve_round"] == 1
            seen_goals.extend(goals or ())
        except BaseException as exc:
            fix_errors.append(exc)
            raise
        finally:
            fix_entered.set()
            third_release.set()
        await fix_release.wait()
        folder = folder_of(session)
        try:
            await git_work.commit(str(folder), session.title)
        except git_work.NothingToCommit:
            pass
        await git_merge.begin_merge(str(folder), "main")
        resolved = re.sub(
            r"(?ms)^<<<<<<< .*?^>>>>>>> [^\n]*",
            "Rate limits and Router",
            (folder / "a.txt").read_text(),
        )
        (folder / "a.txt").write_text(resolved)
        assert await git_merge.conclude_merge(str(folder)) is True

    monkeypatch.setattr(office.keeper.lander, "_go", gate_third_go)
    monkeypatch.setattr(office.keeper.clashes, "fix", fake_fix)
    started = await office.keeper.lander.start_batch(str(office.repo), "main", specs, auto_resolve=True)
    batch_id_holder.append(started["batch_id"])
    await asyncio.wait_for(fix_entered.wait(), timeout=30)
    assert not fix_errors, fix_errors[0]

    # Third session merges while second is detached resolving its clash.
    await office.until(third, lambda work: work.why == "in_main", 30)
    assert any("Goal of “Rate limits”:" in goal for goal in seen_goals), seen_goals
    assert any("Goal of “Router”:" in goal for goal in seen_goals), seen_goals
    joined = "\n".join(seen_goals)
    assert env_secret not in joined and api_secret not in joined

    fix_release.set()
    await office.until(second, lambda work: work.why == "in_main", 30)
    row = await _wait_batch_idle(office, started["batch_id"])
    assert row["state"] == "done"
    lines = (office.repo / "a.txt").read_text().splitlines()
    assert lines[4] == "Rate limits and Router" and lines[17] == "CSV export"


async def test_auto_resolve_aborts_if_cancelled_during_goals_and_preserves_fix_error(
    office: Office, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = await _batch_worker(office, "First edit", 5)
    second = await _batch_worker(office, "Second edit", 5)
    specs = [await _spec_for(office, s) for s in (first, second)]

    in_goals = asyncio.Event()
    wait_forever = asyncio.Event()
    fix_called = False

    async def slow_goals(*args: Any, **kwargs: Any) -> list[str]:
        in_goals.set()
        await wait_forever.wait()
        return []

    async def forbid_fix(*args: Any, **kwargs: Any) -> None:
        nonlocal fix_called
        fix_called = True

    monkeypatch.setattr(office.keeper.lander, "_gather_goals", slow_goals)
    monkeypatch.setattr(office.keeper.clashes, "fix", forbid_fix)
    started = await office.keeper.lander.start_batch(str(office.repo), "main", specs, auto_resolve=True)
    await asyncio.wait_for(in_goals.wait(), timeout=30)
    await office.keeper.lander.cancel_batch(str(office.repo), started["batch_id"])
    assert fix_called is False
    rec2 = office.keeper.record_of(second.id)
    assert rec2 is not None and rec2.resolving_clash is False and rec2.batch_id is None
    await office.until(second, lambda work: work.why == "clash")

    # Preserve error message when clashes.fix raises.
    monkeypatch.setattr(office.keeper.lander, "_gather_goals", lambda *a, **kw: asyncio.sleep(0, result=[]))

    async def failing_fix(*args: Any, **kwargs: Any) -> None:
        raise GitProblem("Cannot start clash helper")

    monkeypatch.setattr(office.keeper.clashes, "fix", failing_fix)
    third = await _batch_worker(office, "Third edit", 5)
    spec_third = await _spec_for(office, third)
    # Force clash after start_batch validation by putting a conflicting commit on main.
    before_commit = await office.keeper.lander.start_batch(str(office.repo), "main", [spec_third], auto_resolve=True)
    put(office.repo, 5, "Manual conflict")
    git(office.repo, "commit", "-qam", "Manual")
    row = await _wait_batch_idle(office, before_commit["batch_id"])
    import json

    stored = json.loads(row["queue_json"])["items"][0]
    rec3 = office.keeper.record_of(third.id)
    assert rec3 is not None and rec3.not_landed == "Cannot start clash helper"
    assert rec3.resolving_clash is False and rec3.batch_id is None
    assert stored["state"] == "failed" and stored["error"] == "Cannot start clash helper"


async def test_auto_resolve_stops_on_binary_clash_round_cap_and_failed_check(
    office: Office, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Binary clash never invokes clashes.fix.
    (office.repo / "pic.bin").write_bytes(b"\0base")
    git(office.repo, "add", "pic.bin")
    git(office.repo, "commit", "-qm", "Add bin")
    bin_one = await office.copy()
    bin_two = await office.copy()
    for s, payload in ((bin_one, b"\0one"), (bin_two, b"\0two")):
        await office.desk.runner.db.update_session(s.id, title="Bin")
        assert await office.desk.says(s, "hi") == "completed"
        await office.step(s, "edit_file", '{"path": "pic.bin"}', lambda p=payload, f=folder_of(s): (f / "pic.bin").write_bytes(p))
        await office.until(s, lambda work: work.next and work.next.do == "land")
    called = False

    async def no_fix(*args: Any, **kwargs: Any) -> None:
        nonlocal called
        called = True

    monkeypatch.setattr(office.keeper.clashes, "fix", no_fix)
    specs = [await _spec_for(office, s) for s in (bin_one, bin_two)]
    started = await office.keeper.lander.start_batch(str(office.repo), "main", specs, auto_resolve=True)
    await _wait_batch_idle(office, started["batch_id"])
    assert called is False
    assert (await office.until(bin_two, lambda work: work.why == "clash")).state == "needs_you"
    assert (folder_of(bin_two) / "pic.bin").read_bytes() == b"\0two"

    # Failed check after clash resolution does not re-enqueue.
    await office.keeper.checker.choose(bin_one, [WrittenCheck(command="grep -q 'must exist' a.txt")])
    c1 = await _batch_worker(office, "Keep one", 5)
    c2 = await _batch_worker(office, "Keep two", 5)
    await office.do(c1, "check")
    await office.do(c2, "check")
    await office.until(c1, lambda work: work.why == "checks_failed")
    await office.until(c2, lambda work: work.why == "checks_failed")
    await office.keeper.checker.choose(bin_one, [WrittenCheck(command="grep -q 'Keep' a.txt")])
    await office.do(c1, "check")
    await office.do(c2, "check")
    await office.until(c1, lambda work: work.why == "checked")
    await office.until(c2, lambda work: work.why == "checked")

    async def bad_resolve(session: SessionSummary, goals: Any = None) -> None:
        import re

        folder = folder_of(session)
        try:
            await git_work.commit(str(folder), session.title)
        except git_work.NothingToCommit:
            pass
        await git_merge.begin_merge(str(folder), "main")
        resolved = re.sub(
            r"(?ms)^<<<<<<< .*?^>>>>>>> [^\n]*",
            "Dropped keyword",
            (folder / "a.txt").read_text(),
        )
        (folder / "a.txt").write_text(resolved)
        assert await git_merge.conclude_merge(str(folder)) is True

    monkeypatch.setattr(office.keeper.clashes, "fix", bad_resolve)
    started2 = await office.keeper.lander.start_batch(
        str(office.repo), "main", [await _spec_for(office, c1), await _spec_for(office, c2)], auto_resolve=True
    )
    await _wait_batch_idle(office, started2["batch_id"])
    assert (await office.until(c2, lambda work: work.why == "checks_failed")).state == "needs_you"
    assert "Dropped keyword" not in (office.repo / "a.txt").read_text()

    # An agent is asked again while main moves on under it, but not for ever, and the file is named.
    monkeypatch.setattr(office.keeper.checker, "run", lambda *a, **kw: asyncio.sleep(0))
    await office.keeper.checker.choose(bin_one, [])
    r1 = await _batch_worker(office, "Stuck base", 5)
    r2 = await _batch_worker(office, "Stuck again", 5)
    fix_calls = 0

    async def no_progress(session: SessionSummary, goals: Any = None) -> None:
        nonlocal fix_calls
        fix_calls += 1
        folder = str(folder_of(session))
        if fix_calls <= 3:
            subprocess.run(["git", "-C", folder, "merge", "--abort"], capture_output=True)
            (office.repo / "a.txt").write_text(f"main moved on {fix_calls}\n")
            await git_work.commit(str(office.repo), f"Main moves on {fix_calls}")
        if not await git_merge.is_merging(folder):
            try:
                await git_work.commit(folder, session.title)
            except git_work.NothingToCommit:
                pass
            await git_merge.begin_merge(folder, "main")

    monkeypatch.setattr(office.keeper.clashes, "fix", no_progress)
    monkeypatch.setattr(office.desk.runner, "is_running", lambda session_id: fix_calls > 0 and session_id == r2.id)
    monkeypatch.setattr(office.keeper.lander, "_wait_resolve_settled", lambda *a: asyncio.sleep(0))
    started3 = await office.keeper.lander.start_batch(
        str(office.repo), "main", [await _spec_for(office, r1), await _spec_for(office, r2)], auto_resolve=True
    )
    await _wait_batch_idle(office, started3["batch_id"])
    record = office.keeper.record_of(r2.id)
    assert record is not None and record.resolve_round == fix_calls
    assert fix_calls == 5  # three times something new, then twice nothing
    assert await git_merge.is_merging(str(folder_of(r2)))
    assert "a.txt" in str((await office.keeper.lander.queue_picture(str(office.repo), target="main")).reason)


async def test_batch_halts_on_lost(office: Office, monkeypatch: pytest.MonkeyPatch) -> None:
    import json

    first, second, third = [
        await _batch_worker(office, title, line)
        for title, line in (("Lost one", 2), ("Waiting two", 10), ("Waiting three", 18))
    ]
    specs = [await _spec_for(office, s) for s in (first, second, third)]

    async def loses(folder: str, ours: str, theirs: str, message: str) -> str:
        return git(Path(folder), "commit-tree", f"{ours}^{{tree}}", "-p", ours, "-p", theirs, "-m", message)

    monkeypatch.setattr(git_merge, "join", loses)
    started = await office.keeper.lander.start_batch(str(office.repo), "main", specs, auto_resolve=True)
    row = await _wait_batch_idle(office, started["batch_id"])
    assert row["state"] == "halted"
    payload = json.loads(row["queue_json"])
    assert payload["reason"] == words.batch_halted_lost(1, "main")
    items = {item["session_id"]: item for item in payload["items"]}
    assert items[first.id]["state"] == "failed"
    assert items[second.id]["state"] == "cancelled"
    assert items[third.id]["state"] == "cancelled"
    assert (await office.until(first, lambda work: work.why == "lost")).state == "needs_you"
    assert "Waiting two" not in (office.repo / "a.txt").read_text()
    queue = await office.keeper.lander.queue_picture(str(office.repo), target="main")
    assert queue.state == "halted" and queue.reason == words.batch_halted_lost(1, "main")


async def test_clean_up_always_trash_and_project_picture_fields(office: Office, monkeypatch: pytest.MonkeyPatch) -> None:
    from hypergravity_server.work_projects import ProjectChange

    # Ignore node_modules so lands() keeps it as a tool cache rather than committing it.
    (office.repo / ".gitignore").write_text("build/\nnode_modules/\n")
    git(office.repo, "commit", "-qam", "Ignore node_modules")
    session = await _batch_worker(office, "Trash me", 5)
    folder = folder_of(session)
    (folder / "node_modules" / "pkg").mkdir(parents=True)
    (folder / "node_modules" / "pkg" / "index.js").write_text("cached")
    await lands(office, session)
    picture = await _looked_picture(office)
    assert picture.auto_trash_hours == 24
    assert picture.strip_agent_names is False
    assert picture.fetch_before_merge is True
    done_piece = next(p for p in picture.pieces if p.session == session.id)
    assert done_piece.auto_trash_at is not None

    # Disabling auto-trash clears auto_trash_at, and revoke_hooks removes approved hooks.
    await office.projects.change(
        str(office.repo), approved_hooks={"pre-commit": "a" * 64, "pre-push": "b" * 64}
    )
    changed = await office.keeper.projects.change(
        str(office.repo),
        ProjectChange(
            auto_trash_hours=None,
            strip_agent_names=True,
            fetch_before_merge=False,
            host_kind="gitlab",
            host_account="sam",
            revoke_hooks=["pre-commit"],
        ),
    )
    assert changed.auto_trash_hours is None and changed.strip_agent_names is True and changed.fetch_before_merge is False
    assert changed.host.kind == "gitlab" and changed.host.account == "sam"
    assert office.projects.of(str(office.repo)).approved_hooks == {"pre-push": "b" * 64}
    after_off = await _looked_picture(office)
    assert next(p for p in after_off.pieces if p.session == session.id).auto_trash_at is None

    await office.keeper.projects.change(str(office.repo), ProjectChange(revoke_hooks="all"))
    assert office.projects.of(str(office.repo)).approved_hooks == {}

    # Incomplete landed copy is refused for always_trash=True.
    record = office.keeper.record_of(session.id)
    assert record is not None and record.facts is not None
    real_look = office.keeper.look

    async def incomplete_look(
        sid: str, *, run_guard: bool = False, update_read_first: bool = True
    ) -> Any:
        facts = await real_look(sid, run_guard=run_guard, update_read_first=update_read_first)
        assert facts is not None
        return facts.model_copy(update={"landed": facts.landed.model_copy(update={"is_complete": False})})

    office.keeper.look = incomplete_look  # type: ignore[method-assign]
    with pytest.raises(GitProblem):
        await office.keeper.lander.clean_up(session, always_trash=True)
    office.keeper.look = real_look  # type: ignore[method-assign]

    # The automatic path requires a complete sample and an idle folder.
    from hypergravity_server.engine import EngineProblem

    projects = office.keeper.projects
    ask = projects._engine.ask
    samples = iter(["timeout", "busy", "idle"])

    async def sample(what: str, **options: Any) -> Any:
        if what != "running":
            return await ask(what, **options)
        assert str(folder) in options["paths"]
        state = next(samples)
        if state == "timeout":
            raise EngineProblem("No sample")
        busy = dict(pid=42, name="server", command="server", folder=str(folder), started_at="now",
                    seconds=2, ports=[], memory=1024, cpu=0, is_agent=False, is_left_over=False, runs_away=False)
        return {"programs": [busy] if state == "busy" else []}

    monkeypatch.setattr(projects._engine, "ask", sample)
    for _ in range(2):
        with pytest.raises(GitProblem):
            await office.keeper.lander.clean_up(session, always_trash=True)
        assert folder.is_dir() and not record.in_trash

    # Clean landed copy moves to Trash without node_modules and records trashed_at.
    await office.keeper.lander.clean_up(session, always_trash=True)
    trashed = Path(os.environ["HYPERGRAVITY_TRASH"]) / folder.name
    assert not folder.exists() and trashed.is_dir() and not (trashed / "node_modules").exists()
    assert record.in_trash is True and record.trashed_at is not None


async def test_origins_landed_branch_commit_and_never_followed_for_put_into(
    office: Office, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hypergravity_server.work_why import WorkWhy

    why = WorkWhy(db=office.desk.runner.db)
    landed_calls: list[tuple[str, str, Any]] = []
    followed_calls: list[tuple[str, str]] = []
    real_landed = why.landed
    real_followed = why.followed

    async def spy_landed(session: str, commit: str, checks: Any = None, **kwargs: Any) -> None:
        landed_calls.append((session, commit, checks))
        await real_landed(session, commit, checks, **kwargs)

    async def spy_followed(old: str, new: str, **kwargs: Any) -> None:
        followed_calls.append((old, new))
        await real_followed(old, new, **kwargs)

    why.landed = spy_landed  # type: ignore[method-assign]
    why.followed = spy_followed  # type: ignore[method-assign]
    office.keeper.origins = why  # type: ignore[attr-defined]
    try:
        session = await _batch_worker(office, "Origin test", 5)
        folder = folder_of(session)
        before_text = "".join(f"line {n}\n" for n in range(1, 21))
        after_text = (folder / "a.txt").read_text()
        await why.wrote(session.id, "Limit rate to 10", "tc-1", "codex", "a.txt", before_text, after_text, folder=folder)
        await office.keeper.checker.choose(session, [WrittenCheck(command="true", name="smoke")])
        # Advance main on a separate line so take_in also creates a branch merge commit.
        put(office.repo, 19, "main moved")
        git(office.repo, "commit", "-qam", "Main moved")

        co_author = "-".join(("Co", "Authored", "By"))
        await office.projects.change(str(office.repo), strip_agent_names=True)
        work = await lands(office, session, message=f"Add limit\n\n{co_author}: Codex <codex@openai.com>")
        assert work.why == "in_main"
        merge_sha = git(office.repo, "rev-parse", "main")
        merge_parent2 = git(office.repo, "rev-parse", "main^2")
        branch_sha = git(folder, "rev-parse", "HEAD^1")
        assert len(landed_calls) == 1
        assert landed_calls[0][0] == session.id
        assert landed_calls[0][1] == branch_sha
        assert landed_calls[0][1] not in (merge_sha, merge_parent2)
        assert landed_calls[0][2] is not None and landed_calls[0][2]["state"] == "passed"
        assert followed_calls == []
        assert "Codex" not in git(office.repo, "log", "-1", "--format=%B", branch_sha)

        found = await why.why(office.repo, "a.txt", 5, (office.repo / "a.txt").read_text())
        assert found.kind == "step" and found.commit == branch_sha and found.message == "Limit rate to 10"
    finally:
        await why.close()


async def test_stacked_parent_and_squash_merged_parent(office: Office) -> None:
    parent = await _batch_worker(office, "Parent feature", 5)
    parent_folder = folder_of(parent)
    git(parent_folder, "commit", "-qam", "Parent commit")
    parent_tip = git(parent_folder, "rev-parse", "HEAD")
    parent_branch = git(parent_folder, "symbolic-ref", "--short", "HEAD")

    child_id = "child-stack-1"
    child_folder = Path(await git_work.make_copy(str(office.repo), child_id, base_commit=parent_tip))
    child = await office.desk.runner.db.create_session(
        session_id=child_id,
        title="Child feature",
        workspace_path=str(child_folder),
        copy_of=str(office.repo),
        agent_id="claude",
        agent_mode="agent",
        model_id="default",
    )
    await office.keeper.created(child)
    assert await office.desk.says(child, "child work") == "completed"
    await office.step(child, "edit_file", '{"path": "a.txt"}', lambda: put(child_folder, 12, "Child feature"))
    await office.until(child, lambda work: work.next and work.next.do == "land")
    await office.keeper.look(parent.id)
    await office.keeper.look(child.id)

    eligible = await office.keeper.lander.eligible(str(office.repo), target="main")
    assert [e.session_id for e in eligible] == [parent.id, child.id]
    assert eligible[1].parent_branch == parent_branch

    # Squash-merge parent into main (loses Git commit ancestry).
    git(office.repo, "merge", "-q", "--squash", parent_branch)
    git(office.repo, "commit", "-qm", "Squash parent")
    await office.keeper.look(parent.id)
    await office.keeper.look(child.id)
    after_squash = await office.keeper.lander.eligible(str(office.repo), target="main")
    assert [e.session_id for e in after_squash] == [child.id]
    assert after_squash[0].parent_branch == parent_branch


async def test_work_clashes_fix_scrubs_direct_goals(office: Office, monkeypatch: pytest.MonkeyPatch) -> None:
    env_secret = "kumquat_secret_token_99"
    api_secret = "sk-abcdef1234567890abcdef"
    (office.repo / ".env").write_text(f"API_SECRET={env_secret}\n")
    (office.repo / ".gitignore").write_text("build/\n.env\n")
    git(office.repo, "add", ".gitignore")
    git(office.repo, "commit", "-qm", "Ignore env")

    session = await _batch_worker(office, "Rate limits", 5)
    put(office.repo, 5, "Other line")
    git(office.repo, "commit", "-qam", "Other")
    await office.until(session, lambda work: work.why == "clash")
    office.desk.runner.nets._of.clear()

    captured: list[str] = []

    async def capture_msg(session_id: str, content: str, **kwargs: Any) -> None:
        captured.append(content)

    monkeypatch.setattr(office.desk.runner, "handle_user_message", capture_msg)
    await office.keeper.clashes.fix(
        session,
        goals=[words.clash_goal("Other", f"Use {env_secret} and token={api_secret}")],
    )
    assert len(captured) == 1
    assert "Goal of “Other”:" in captured[0]
    assert env_secret not in captured[0] and api_secret not in captured[0]


async def test_batch_cancel_finishing_blocks_new_batch_and_terminal_states_stay(
    office: Office, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    from hypergravity_server.work_landing import BatchConflict

    first, second, third = [
        await _batch_worker(office, title, line)
        for title, line in (("Finishing loss", 2), ("Cancelled two", 10), ("Later three", 18))
    ]
    specs = [await _spec_for(office, s) for s in (first, second, third)]
    entered_merge = asyncio.Event()
    release_merge = asyncio.Event()

    async def losing_put(folder: str, ours: str, theirs: str, message: str) -> str:
        return git(Path(folder), "commit-tree", f"{ours}^{{tree}}", "-p", ours, "-p", theirs, "-m", message)

    real_put = git_merge.put_into

    async def pause_put(root: str, branch: str, tip: str, checked: str, **kwargs: Any) -> str:
        if not entered_merge.is_set():
            entered_merge.set()
            await release_merge.wait()
        return await real_put(root, branch, tip, checked, **kwargs)

    monkeypatch.setattr(git_merge, "join", losing_put)
    monkeypatch.setattr(git_merge, "put_into", pause_put)
    started = await office.keeper.lander.start_batch(str(office.repo), "main", specs[:2], auto_resolve=True)
    batch_id = started["batch_id"]
    await asyncio.wait_for(entered_merge.wait(), timeout=20)
    cancelled = await office.keeper.lander.cancel_batch(str(office.repo), batch_id)
    assert cancelled == {"cancelled": [second.id], "finishing": [first.id]}

    # A new batch is rejected while first is still finishing its merge/prove steps.
    with pytest.raises(BatchConflict, match=words.BATCH_ALREADY_RUNNING):
        await office.keeper.lander.start_batch(str(office.repo), "main", [specs[2]], auto_resolve=True)

    release_merge.set()
    await ends(office, first)
    row = await office.desk.runner.db.get_merge_batch(batch_id)
    assert row is not None and row["state"] == "halted"
    payload = json.loads(row["queue_json"])
    assert payload["reason"] == words.batch_halted_lost(1, "main")
    items = {item["session_id"]: item for item in payload["items"]}
    assert items[first.id]["state"] == "failed"

    # Late cancel on halted batch (in memory and DB fallback) leaves halted state and reason intact.
    assert await office.keeper.lander.cancel_batch(str(office.repo), batch_id) == {"cancelled": [], "finishing": []}
    office.keeper.lander._batches.pop(str(office.repo), None)
    assert await office.keeper.lander.cancel_batch(str(office.repo), batch_id) == {"cancelled": [], "finishing": []}
    after = await office.desk.runner.db.get_merge_batch(batch_id)
    assert after is not None and after["state"] == "halted"
    assert json.loads(after["queue_json"])["reason"] == words.batch_halted_lost(1, "main")

    # Late cancel on a done batch leaves it done.
    monkeypatch.setattr(git_merge, "put_into", real_put)
    monkeypatch.undo()
    done_start = await office.keeper.lander.start_batch(str(office.repo), "main", [await _spec_for(office, third)])
    done_row = await _wait_batch_idle(office, done_start["batch_id"])
    assert done_row["state"] == "done"
    assert await office.keeper.lander.cancel_batch(str(office.repo), done_start["batch_id"]) == {
        "cancelled": [],
        "finishing": [],
    }
    assert (await office.desk.runner.db.get_merge_batch(done_start["batch_id"]))["state"] == "done"  # type: ignore[index]


async def test_sibling_sessions_not_stacked_and_on_target_ignored(office: Office) -> None:
    sib_a = await _batch_worker(office, "Sibling A", 2)
    sib_b = await _batch_worker(office, "Sibling B", 12)
    spec_a = await _spec_for(office, sib_a)
    spec_b = await _spec_for(office, sib_b)

    # Also add a session sitting on main so target=None never indexes it as a parent branch.
    on_main = await office.desk.session("claude")
    await office.keeper.created(on_main)
    rec_main = office.keeper.record_of(on_main.id)
    assert rec_main is not None
    rec_main.facts = Facts(
        is_repo=True,
        branch="main",
        target="main",
        commits=2,
        tip=git(office.repo, "rev-parse", "main"),
        base="1" * 40,
        target_tip="2" * 40,
    )

    eligible_none = await office.keeper.lander.eligible(str(office.repo), target=None)
    by_id = {e.session_id: e for e in eligible_none}
    assert by_id[sib_a.id].parent_branch is None
    assert by_id[sib_b.id].parent_branch is None

    started = await office.keeper.lander.start_batch(str(office.repo), "main", [spec_b, spec_a])
    assert started["queued"] == [sib_b.id, sib_a.id]
    row = await _wait_batch_idle(office, started["batch_id"])
    assert row["state"] == "done"


async def test_gather_goals_uses_first_parent_and_excludes_unrelated_merge(
    office: Office, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Alpha edits a.txt line 5, beta edits only c.txt, and gamma edits a.txt line 5 (clashing with alpha).
    alpha = await _batch_worker(office, "Alpha", 5, prompt="Edit line 5 for alpha")
    beta = await office.copy()
    await office.desk.runner.db.update_session(beta.id, title="Beta")
    assert await office.desk.says(beta, "Add unrelated file c.txt") == "completed"
    await office.step(beta, "write_file", '{"path": "c.txt"}', lambda: (folder_of(beta) / "c.txt").write_text("beta\n"))
    await office.until(beta, lambda work: work.next and work.next.do == "land")
    gamma = await _batch_worker(office, "Gamma", 5, prompt="Edit line 5 for gamma")

    seen_goals: list[str] = []

    async def capture_fix(session: SessionSummary, goals: Any = None) -> None:
        seen_goals.extend(goals or ())

    monkeypatch.setattr(office.keeper.clashes, "fix", capture_fix)
    specs = [await _spec_for(office, s) for s in (alpha, beta, gamma)]
    started = await office.keeper.lander.start_batch(str(office.repo), "main", specs, auto_resolve=True)
    await _wait_batch_idle(office, started["batch_id"])
    # Confirm beta created a take_in merge commit before merging into main.
    assert git(folder_of(beta), "log", "-1", "--format=%P").count(" ") == 1
    joined = "\n".join(seen_goals)
    assert "Goal of “Alpha”:" in joined
    assert "Goal of “Gamma”:" in joined
    assert "Goal of “Beta”:" not in joined


async def test_start_batch_rechecks_after_look_and_claims_entry_before_save(
    office: Office, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hypergravity_server.work_landing import BatchConflict

    first = await _batch_worker(office, "Race one", 2)
    second = await _batch_worker(office, "Race two", 12)
    spec1 = await _spec_for(office, first)
    spec2 = await _spec_for(office, second)

    real_look = office.keeper.look
    interfered = False

    async def sneak_single_land(
        sid: str, *, run_guard: bool = False, update_read_first: bool = True
    ) -> Any:
        nonlocal interfered
        res = await real_look(sid, run_guard=run_guard, update_read_first=update_read_first)
        if sid == second.id and not interfered:
            interfered = True
            await office.keeper.lander.start(first, None)
        return res

    monkeypatch.setattr(office.keeper, "look", sneak_single_land)
    with pytest.raises(BatchConflict) as race_exc:
        await office.keeper.lander.start_batch(str(office.repo), "main", [spec1, spec2])
    assert first.id in race_exc.value.reasons
    assert await office.desk.runner.db.load_merge_batches(str(office.repo)) == []
    await ends(office, first)

    # Entries and live.landing are claimed before _save_batch awaits, and rolled back on failure.
    monkeypatch.setattr(office.keeper, "look", real_look)
    third = await _batch_worker(office, "Save fail", 18)
    spec3 = await _spec_for(office, third)
    seen_entry_during_save = False
    seen_landing_during_save = False

    async def failing_save(batch: Any) -> None:
        nonlocal seen_entry_during_save, seen_landing_during_save
        seen_entry_during_save = office.keeper.lander._entry(third.id) is not None
        seen_landing_during_save = office.keeper.live(third.id).landing is not None
        with pytest.raises(GitProblem, match=words.NOT_OFFERED):
            await office.keeper.lander.start(third, None)
        raise OSError("disk full")

    monkeypatch.setattr(office.keeper.lander, "_save_batch", failing_save)
    with pytest.raises(GitProblem, match="disk full"):
        await office.keeper.lander.start_batch(str(office.repo), "main", [spec3])
    assert seen_entry_during_save is True and seen_landing_during_save is True
    assert office.keeper.lander._entry(third.id) is None
    assert office.keeper.live(third.id).landing is None
    assert office.keeper.lander._batch_for(str(office.repo)) is None
    rec3 = office.keeper.record_of(third.id)
    assert rec3 is not None and rec3.batch_id is None and rec3.landing_pending is False


async def test_cancel_and_halt_during_auto_resolve_stop_running_agent(
    office: Office, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Cancel batch while detached auto-resolve has an active agent run.
    first = await _batch_worker(office, "Base edit", 5)
    second = await _batch_worker(office, "Clashing edit", 5)
    specs = [await _spec_for(office, s) for s in (first, second)]
    agent_running: set[str] = set()
    stopped_agents: list[str] = []
    fix_started = asyncio.Event()

    real_is_running = office.desk.runner.is_running
    real_stop = office.desk.runner.stop

    def spy_is_running(sid: str) -> bool:
        return sid in agent_running or real_is_running(sid)

    async def spy_stop(sid: str, **kwargs: Any) -> None:
        stopped_agents.append(sid)
        agent_running.discard(sid)
        await real_stop(sid, **kwargs)

    async def fake_fix(session: SessionSummary, goals: Any = None) -> None:
        agent_running.add(session.id)
        fix_started.set()

    monkeypatch.setattr(office.desk.runner, "is_running", spy_is_running)
    monkeypatch.setattr(office.desk.runner, "stop", spy_stop)
    monkeypatch.setattr(office.keeper.clashes, "fix", fake_fix)

    started = await office.keeper.lander.start_batch(str(office.repo), "main", specs, auto_resolve=True)
    await asyncio.wait_for(fix_started.wait(), timeout=20)
    await office.keeper.lander.cancel_batch(str(office.repo), started["batch_id"])
    assert stopped_agents == [second.id]
    assert second.id not in agent_running

    # Halt on lost while another session is resolving also stops that session's running agent.
    stopped_agents.clear()
    fix_started.clear()
    third = await _batch_worker(office, "Lost base", 5)
    fourth = await _batch_worker(office, "Resolving peer", 5)
    fifth = await _batch_worker(office, "Lost trigger", 18)
    specs2 = [await _spec_for(office, s) for s in (third, fourth, fifth)]

    async def loses(folder: str, ours: str, theirs: str, message: str) -> str:
        return git(Path(folder), "commit-tree", f"{ours}^{{tree}}", "-p", ours, "-p", theirs, "-m", message)

    real_join = git_merge.join

    async def lose_on_fifth(folder: str, ours: str, theirs: str, message: str) -> str:
        if " into " not in message and Path(folder).resolve() == folder_of(fifth).resolve():
            await asyncio.wait_for(fix_started.wait(), timeout=20)
            return await loses(folder, ours, theirs, message)
        return await real_join(folder, ours, theirs, message)

    monkeypatch.setattr(git_merge, "join", lose_on_fifth)
    started2 = await office.keeper.lander.start_batch(str(office.repo), "main", specs2, auto_resolve=True)
    row = await _wait_batch_idle(office, started2["batch_id"])
    assert row["state"] == "halted"
    assert fourth.id in stopped_agents
    assert fourth.id not in agent_running


async def test_excluded_parts_blocked_from_batch_and_auto_resolve(
    office: Office, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hypergravity_server.work_landing import BatchConflict

    session = await _batch_worker(office, "Excluded clash", 5)
    spec = await _spec_for(office, session)
    record = office.keeper.record_of(session.id)
    assert record is not None
    record.excluded_parts = {"a.txt": ["h1"]}

    assert await office.keeper.lander.eligible(str(office.repo), target="main") == []
    with pytest.raises(BatchConflict) as exc:
        await office.keeper.lander.start_batch(str(office.repo), "main", [spec], auto_resolve=True)
    assert session.id in exc.value.reasons

    # If excluded_parts is set after start_batch (or on a single land), _land aborts before auto-resolve.
    record.excluded_parts = {}
    fix_called = False

    async def forbid_fix(*args: Any, **kwargs: Any) -> None:
        nonlocal fix_called
        fix_called = True

    monkeypatch.setattr(office.keeper.clashes, "fix", forbid_fix)
    folder = folder_of(session)
    before_head = git(folder, "rev-parse", "HEAD")
    started = await office.keeper.lander.start_batch(str(office.repo), "main", [spec], auto_resolve=True)
    put(office.repo, 5, "Main edit")
    git(office.repo, "commit", "-qam", "Main clash")
    record.excluded_parts = {"a.txt": ["h1"]}

    row = await _wait_batch_idle(office, started["batch_id"])
    assert row["state"] == "done"
    assert fix_called is False
    assert git(folder, "rev-parse", "HEAD") == before_head
    assert record.not_landed is not None and "left out" in record.not_landed


async def test_batch_auto_resolve_propagates_taint_from_clashing_goal(
    office: Office, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = await _batch_worker(office, "Issue PR", 5, prompt="Handle untrusted issue #88 text")
    second = await _batch_worker(office, "Clean worker", 5, prompt="Refactor line 5")
    await office.desk.runner.db.update_session(second.id, agent_mode="auto")
    await office.keeper.taint(first.id, "github issue #88")
    specs = [await _spec_for(office, s) for s in (first, second)]

    seen_taint_during_fix: list[str] = []
    seen_goals: list[str] = []

    async def inspect_fix(session: SessionSummary, goals: Any = None) -> None:
        seen_goals.extend(goals or ())
        seen_taint_during_fix.extend(office.keeper.tainted_by(session.id))

    monkeypatch.setattr(office.keeper.clashes, "fix", inspect_fix)
    started = await office.keeper.lander.start_batch(str(office.repo), "main", specs, auto_resolve=True)
    await _wait_batch_idle(office, started["batch_id"])

    assert any("Goal of “Issue PR”:" in goal for goal in seen_goals), seen_goals
    assert "github issue #88" in seen_taint_during_fix
    assert "github issue #88" in office.keeper.tainted_by(second.id)


async def test_gather_goals_skips_unrelated_on_target_session(
    office: Office, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Earlier session on main should not match Alpha's merge commit M_alpha once main advances.
    old = await office.desk.session("claude")
    await office.desk.runner.db.update_session(old.id, title="Old docs")
    assert await office.desk.says(old, "Update README only") == "completed"
    await office.step(old, "write_file", '{"path": "README.md"}', lambda: (office.repo / "README.md").write_text("docs\n"))
    await office.until(old, lambda work: work.next and work.next.do == "commit")
    git(office.repo, "add", "README.md")
    git(office.repo, "commit", "-qm", "Old docs commit")

    alpha = await _batch_worker(office, "Alpha", 5, prompt="Edit line 5 for alpha")
    gamma = await _batch_worker(office, "Gamma", 5, prompt="Edit line 5 for gamma")
    # Both sessions must be eligible when the person starts the queue.
    lander = office.keeper.lander
    gather = lander._gather_goals

    async def refresh_old(*args: Any, **kwargs: Any) -> Any:
        await office.keeper.look(old.id)
        facts = office.keeper.records[old.id].facts
        assert facts is not None and facts.is_on_target and facts.tip == git(office.repo, "rev-parse", "main")
        return await gather(*args, **kwargs)

    monkeypatch.setattr(lander, "_gather_goals", refresh_old)
    seen_goals: list[str] = []

    async def capture_fix(session: SessionSummary, goals: Any = None) -> None:
        seen_goals.extend(goals or ())

    monkeypatch.setattr(office.keeper.clashes, "fix", capture_fix)
    started = await office.keeper.lander.start_batch(
        str(office.repo), "main", [await _spec_for(office, s) for s in (alpha, gamma)], auto_resolve=True
    )
    await _wait_batch_idle(office, started["batch_id"])

    joined = "\n".join(seen_goals)
    assert "Goal of “Alpha”:" in joined
    assert "Goal of “Gamma”:" in joined
    assert "Goal of “Old docs”:" not in joined


async def test_resolve_reenqueue_save_failure_closes_batch_cleanly(
    office: Office, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    import re

    first = await _batch_worker(office, "First edit", 5)
    second = await _batch_worker(office, "Second edit", 5)
    third = await _batch_worker(office, "Third edit", 18)
    specs = [await _spec_for(office, s) for s in (first, second)]

    async def resolve_cleanly(session: SessionSummary, goals: Any = None) -> None:
        folder = folder_of(session)
        try:
            await git_work.commit(str(folder), session.title)
        except git_work.NothingToCommit:
            pass
        await git_merge.begin_merge(str(folder), "main")
        resolved = re.sub(r"(?ms)^<<<<<<< .*?^>>>>>>> [^\n]*", "First and second", (folder / "a.txt").read_text())
        (folder / "a.txt").write_text(resolved)
        assert await git_merge.conclude_merge(str(folder)) is True

    real_save_batch = office.keeper.lander._save_batch
    failed_once = False

    async def fail_batch_on_reenqueue(batch: Any) -> None:
        nonlocal failed_once
        if not failed_once and any(
            item.session_id == second.id and item.state == "waiting" and item.resolve_round == 1
            for item in batch.items
        ):
            failed_once = True
            raise OSError("disk full")
        await real_save_batch(batch)

    monkeypatch.setattr(office.keeper.clashes, "fix", resolve_cleanly)
    monkeypatch.setattr(office.keeper.lander, "_save_batch", fail_batch_on_reenqueue)
    started = await office.keeper.lander.start_batch(str(office.repo), "main", specs, auto_resolve=True)
    row = await _wait_batch_idle(office, started["batch_id"])
    assert failed_once is True
    assert row["state"] == "done"
    items = {item["session_id"]: item for item in json.loads(row["queue_json"])["items"]}
    assert items[second.id]["state"] == "failed" and items[second.id]["error"] == "disk full"
    rec2 = office.keeper.record_of(second.id)
    assert rec2 is not None and rec2.batch_id is None and rec2.landing_pending is False
    saved_work = await office.desk.runner.db.load_work()
    assert "landing_pending" not in json.loads(saved_work[second.id])
    assert office.keeper.lander._entry(second.id) is None

    # Follow-up batch is not blocked by the completed batch.
    next_start = await office.keeper.lander.start_batch(str(office.repo), "main", [await _spec_for(office, third)])
    assert (await _wait_batch_idle(office, next_start["batch_id"]))["state"] == "done"


async def test_save_batch_scrubs_project_env_secrets_when_nets_cold(office: Office) -> None:
    import json

    from hypergravity_server.work_landing import _Batch, _BatchItem

    env_secret = "zebrafish_quartz_lantern_42"
    (office.repo / ".env").write_text(f"APP_TOKEN={env_secret}\n")
    (office.repo / ".gitignore").write_text("build/\n.env\n")
    git(office.repo, "add", ".gitignore")
    git(office.repo, "commit", "-qm", "Ignore env")

    session = await _batch_worker(office, f"Use {env_secret}", 5)
    office.desk.runner.nets._of.clear()

    batch = _Batch(
        batch_id="scrub1",
        project=str(office.repo),
        target="main",
        auto_resolve=True,
        state="halted",
        reason=f"Stopped on {env_secret}",
        items=[
            _BatchItem(
                session_id=session.id,
                title=f"Title with {env_secret}",
                state="failed",
                step="failed",
                line=f"Line with {env_secret}",
                error=f"Error with {env_secret}",
            )
        ],
    )
    await office.keeper.lander._save_batch(batch)
    row = await office.desk.runner.db.get_merge_batch("scrub1")
    assert row is not None
    assert env_secret not in row["queue_json"]
    parsed = json.loads(row["queue_json"])
    assert env_secret not in parsed["reason"]
    item = parsed["items"][0]
    assert env_secret not in item["title"]
    assert env_secret not in item["line"]
    assert env_secret not in item["error"]


async def test_stack_ordering_survives_parent_advance_and_cleanup(office: Office) -> None:
    parent = await _batch_worker(office, "Stack parent", 5)
    parent_folder = folder_of(parent)
    git(parent_folder, "commit", "-qam", "Parent P1")
    p1 = git(parent_folder, "rev-parse", "HEAD")
    parent_branch = git(parent_folder, "symbolic-ref", "--short", "HEAD")

    child_id = "child-adv-1"
    child_folder = Path(await git_work.make_copy(str(office.repo), child_id, base_commit=p1))
    child = await office.desk.runner.db.create_session(
        session_id=child_id,
        title="Stack child",
        workspace_path=str(child_folder),
        copy_of=str(office.repo),
        agent_id="claude",
        agent_mode="agent",
        model_id="default",
    )
    await office.keeper.created(child)
    assert await office.desk.says(child, "child work") == "completed"
    await office.step(child, "edit_file", '{"path": "a.txt"}', lambda: put(child_folder, 12, "Child edit"))
    await office.until(child, lambda work: work.next and work.next.do == "land")

    # Add a sibling with no commits yet from P1; it must not be mistaken for child's parent.
    sib_id = "sib-adv-2"
    sib_folder = Path(await git_work.make_copy(str(office.repo), sib_id, base_commit=p1))
    sib = await office.desk.runner.db.create_session(
        session_id=sib_id,
        title="Stack sibling",
        workspace_path=str(sib_folder),
        copy_of=str(office.repo),
        agent_id="claude",
        agent_mode="agent",
        model_id="default",
    )
    await office.keeper.created(sib)
    await office.keeper.look(sib.id)

    # Advance parent branch to P2 past child's base P1.
    put(parent_folder, 6, "Parent P2")
    git(parent_folder, "commit", "-qam", "Parent P2")
    await office.keeper.look(parent.id)
    await office.keeper.look(child.id)

    eligible = await office.keeper.lander.eligible(str(office.repo), target="main")
    assert [e.session_id for e in eligible] == [parent.id, child.id]
    assert eligible[1].parent_branch == parent_branch

    # Reversed start_batch input still queues parent before child.
    spec_parent = await _spec_for(office, parent)
    spec_child = await _spec_for(office, child)
    started = await office.keeper.lander.start_batch(str(office.repo), "main", [spec_child, spec_parent])
    assert started["queued"] == [parent.id, child.id]
    assert (await _wait_batch_idle(office, started["batch_id"]))["state"] == "done"

    # Second stacked pair where parent is squash-merged and its copy is removed (is_on_target=True).
    parent2 = await _batch_worker(office, "Squash parent", 2)
    parent2_folder = folder_of(parent2)
    git(parent2_folder, "commit", "-qam", "Squash P1")
    sq_p1 = git(parent2_folder, "rev-parse", "HEAD")
    sq_branch = git(parent2_folder, "symbolic-ref", "--short", "HEAD")

    child2_id = "child-sq-1"
    child2_folder = Path(await git_work.make_copy(str(office.repo), child2_id, base_commit=sq_p1))
    child2 = await office.desk.runner.db.create_session(
        session_id=child2_id,
        title="Squash child",
        workspace_path=str(child2_folder),
        copy_of=str(office.repo),
        agent_id="claude",
        agent_mode="agent",
        model_id="default",
    )
    await office.keeper.created(child2)
    assert await office.desk.says(child2, "child2 work") == "completed"
    await office.step(child2, "edit_file", '{"path": "a.txt"}', lambda: put(child2_folder, 15, "Child2 edit"))
    await office.until(child2, lambda work: work.next and work.next.do == "land")

    git(office.repo, "merge", "-q", "--squash", sq_branch)
    git(office.repo, "commit", "-qm", "Squash parent2 into main")
    git(office.repo, "worktree", "remove", "--force", str(parent2_folder))
    await office.desk.runner.db.update_session(parent2.id, workspace_path=str(office.repo))
    await office.keeper.has_no_copy(parent2.id, str(office.repo))
    await office.keeper.look(child2.id)
    p2_rec = office.keeper.record_of(parent2.id)
    assert p2_rec is not None and p2_rec.facts is not None
    p2_rec.facts = p2_rec.facts.model_copy(
        update={"branch": "main", "tip": git(office.repo, "rev-parse", "main")}
    )
    assert p2_rec.facts.is_on_target is True

    after_cleanup = await office.keeper.lander.eligible(str(office.repo), target="main")
    assert [e.session_id for e in after_cleanup] == [child2.id]
    assert after_cleanup[0].parent_branch == sq_branch


async def test_queue_sends_the_real_clash_message_and_finishes(office: Office, monkeypatch: pytest.MonkeyPatch) -> None:
    from test_work_clashes import DECIDE, answers

    one = await _batch_worker(office, "Headers", 3, prompt="Explain the limit")
    two = await _batch_worker(office, "Router", 3, prompt="Show the route")
    told = answers(office, monkeypatch, DECIDE.format("Headers and Router"))
    lander = office.keeper.lander
    started = await lander.start_batch(str(office.repo), "main", [await _spec_for(office, s) for s in (one, two)])
    work = await office.until(two, lambda w: w.asks, 30)
    assert work.asks and "Explain the limit" in told[0] and "Show the route" in told[0]
    await office.do(two, "allow", asks=work.asks.id)
    assert (await _wait_batch_idle(office, started["batch_id"]))["state"] == "done"
    assert (await ends(office, two)).why == "in_main"
    assert "Headers and Router" in (office.repo / "a.txt").read_text()


async def test_queue_leaves_edits_made_while_waiting_alone(office: Office) -> None:
    session = await _batch_worker(office, "Approved", 3)
    lander = office.keeper.lander
    async with lander._turn_lock(str(office.repo)):
        spec = await _spec_for(office, session)
        started = await lander.start_batch(str(office.repo), "main", [spec])
        put(folder_of(session), 8, "Unreviewed")
    await _wait_batch_idle(office, started["batch_id"])
    assert git(folder_of(session), "rev-parse", "HEAD") == spec["tip"] == git(office.repo, "rev-parse", "main")
    assert (await ends(office, session)).why == "not_landed"


async def test_failed_combination_halts_before_the_next_item(office: Office) -> None:
    import json

    first, second, third = [await _batch_worker(office, title, line) for title, line in
                            (("First", 2), ("Second", 8), ("Third", 17))]
    await office.keeper.checker.choose(first, [WrittenCheck(command="! grep -q First a.txt || ! grep -q Second a.txt")])
    for session in (first, second, third):
        await office.do(session, "check")
        await office.until(session, lambda w: w.why == "checked")
    specs = [await _spec_for(office, s) for s in (first, second, third)]
    started = await office.keeper.lander.start_batch(str(office.repo), "main", specs)
    row = await _wait_batch_idle(office, started["batch_id"])
    assert row["state"] == "halted"
    last = json.loads(row["queue_json"])["items"][-1]
    assert last["state"] == "cancelled" and last["line"] == words.BATCH_NOT_MERGED
    assert not office.keeper.live(third.id).landing
    picture = await office.keeper.lander.queue_picture(str(office.repo))
    stopped = {item.session_id: item.line for item in picture.items}
    assert stopped[third.id] == words.BATCH_NOT_MERGED
    assert (await ends(office, second)).why == "checks_failed"
    assert git(folder_of(third), "rev-parse", "HEAD") == specs[2]["tip"]
    lines = (office.repo / "a.txt").read_text().splitlines()
    assert (lines[1], lines[7], lines[16]) == ("First", "line 8", "line 17")


async def test_failed_batch_restores_the_saved_landing_reason(
    office: Office, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hypergravity_server import i18n
    from hypergravity_server.work_landing import BatchConflict

    first = await _batch_worker(office, "First edit", 5)
    second = await _batch_worker(office, "Second edit", 18)
    specs = [await _spec_for(office, entry) for entry in (first, second)]
    record = office.keeper.record_of(first.id)
    assert record
    reason = words.kept_moving("main")
    record.failed_landing(reason, str)

    async def fail_save(batch: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(office.keeper.lander, "_save_batch", fail_save)
    with pytest.raises(BatchConflict):
        await office.keeper.lander.start_batch(str(office.repo), "main", specs)
    assert record.not_landed == reason
    assert record.landing_reason == i18n.recipe(reason, reason) and record.landing_reason

    # After the refusal is cleared, a failed write must leave both fields clear.
    record.not_landed = record.landing_reason = None
    with pytest.raises(GitProblem, match="disk full"):
        await office.keeper.lander.start_batch(str(office.repo), "main", specs)
    assert record.not_landed is None and record.landing_reason is None
    assert record.batch_id is None and not record.landing_pending


@pytest.mark.parametrize("change", ["dirty", "moved", "pushed", "wrong", "unchecked", "none"])
async def test_undo_last_merge(office: Office, change: str) -> None:
    repo = office.repo
    session = await worker(office)
    if change == "unchecked":
        git(repo, "switch", "-c", "other")
    before = git(repo, "rev-parse", "main")
    work = await lands(office, session)
    tip = git(repo, "rev-parse", "main")
    assert work.landing_id and work.undo_tips == {"main": tip}, work
    tips = dict(work.undo_tips)
    if change == "dirty":
        (repo / "new").write_text("mine")
    if change == "moved":
        git(repo, "commit", "--allow-empty", "-m", "Next")
    if change == "pushed":
        git(repo, "update-ref", "refs/remotes/origin/main", tip)
    if change == "wrong":
        tips["main"] = before
    undo = office.keeper.lander.undo
    if change in {"none", "unchecked"}:
        await undo(session, work.landing_id, tips, False)
        assert git(repo, "rev-parse", "main") == before
        assert git(repo, "status", "--porcelain") == ""
        assert "Rate limits" in (folder_of(session) / "a.txt").read_text()
        assert office.keeper.work_for(session).why != "lost"
    current = git(repo, "rev-parse", "main")
    with pytest.raises(GitProblem):
        await undo(session, work.landing_id, tips, False)
    assert git(repo, "rev-parse", "main") == current
    if change == "dirty":
        assert (repo / "new").read_text() == "mine"
    if change != "wrong":
        assert not office.keeper.work_for(session).undo_tips


@needs_engine
@pytest.mark.parametrize("route", ["/land", "/git/bring-back"])
def test_one_merge_confirmation(client: TestClient, tmp_path: Path, route: str) -> None:
    import time
    from test_sure import CURRENT, see, yes

    repo = make_repo(tmp_path / "plums")
    before = git(repo, "rev-parse", "main")
    session = client.post("/api/sessions", json={"workspace_path": str(repo), "own_copy": True}).json()
    path = f"/api/sessions/{session['id']}"
    copy = Path(session["workspace_path"])
    put(copy, 5, "New lines")
    db = client.app.state.db
    assert client.portal.call(db.begin_run, session["id"], session["created_at"])
    assert client.portal.call(db.end_run, session["id"], "completed")
    git(copy, "commit", "-am", "Change")
    land = path + route
    first = see(client, "POST", land, {})
    assert first["reversible"] and first["undo"] == words.sure_undo_merge("main")
    assert git(repo, "rev-parse", "main") == before
    reply = client.post(land, headers=yes(first), json={})
    assert reply.is_success, reply.text
    for _ in range(200):
        work = client.get(path).json()["session"]["work"]
        if work.get("undo_tips"):
            break
        time.sleep(0.05)
    tip = git(repo, "rev-parse", "main")
    assert work["undo_tips"] == {"main": tip}, work
    undo = path + "/undo-merge"
    body = {"landing_id": work["landing_id"], "expected_tips": work["undo_tips"]}
    assert client.post(undo, json=body, headers=CURRENT).status_code == 409
    view = see(client, "POST", undo, body)
    assert view["warning"] == words.sure_remove_merge("main") and not view["reversible"]
    assert git(repo, "rev-parse", "main") == tip
    (repo / "mine").write_text("keep")
    changed = client.post(undo, json=body, headers=yes(view))
    assert changed.status_code == 409 and changed.json()["sure"]["warning"]
    assert git(repo, "rev-parse", "main") == tip
    (repo / "mine").unlink()
    view = see(client, "POST", undo, body)
    done = client.post(undo, json=body, headers=yes(view))
    assert done.is_success and done.json()["phase"] == "rolled_back", done.text
    assert git(repo, "rev-parse", "main") == before
    assert not done.json()["work"]["undo_tips"]
