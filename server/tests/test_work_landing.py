"""The way of finished work into main, with the real engine and real repositories."""

from __future__ import annotations

import asyncio
import os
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
    return git(folder, "log", "--format=%s", branch).splitlines()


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
        return (1, "", "fatal: something else") if command[1] == "merge" else await real(command, *args, **more)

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
