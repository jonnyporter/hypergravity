"""Clashes that solve themselves on the way into main, with real Git and the real engine."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from office import Office, desk, git, make_repo, needs_engine, office, own_surroundings  # noqa: F401

from hypergravity_server import git_merge
from hypergravity_server.hyg.follow import proof_of
from hypergravity_server.hyg.screen import Screen
from hypergravity_server.models import SessionSummary, SolvedPlace, Work
from hypergravity_server.projects import ChosenCheck
from hypergravity_server.work import WorkRecord
from hypergravity_server.work_checks import WrittenCheck

FILE = '"""Tools."""\n\nimport json\n\n\ndef first() -> str:\n    return json.dumps(1)\n'


def added(name: str) -> str:
    return f"\n\ndef test_{name}() -> str:\n    return json.dumps({name!r})\n"


def commit(folder: Path, message: str = "Something", **files: str | bytes) -> str:
    for name, text in files.items():
        (folder / ".".join(name.rsplit("_", 1))).write_bytes(text.encode() if isinstance(text, str) else text)
    git(folder, "add", "-A")
    git(folder, "commit", "-qm", message)
    return git(folder, "rev-parse", "HEAD")


async def adds(office: Office, session: SessionSummary, name: str, file: str = "test_a.py") -> None:
    path = Path(session.workspace_path) / file
    text = path.read_text() + added(name)
    await office.step(session, "edit_file", f'{{"path": "{file}"}}', lambda: path.write_text(text))


async def worker(office: Office, name: str) -> SessionSummary:
    """A session with a copy that has put a test at the end of test_a.py."""
    made = await office.copy()
    await office.desk.runner.db.update_session(made.id, title=name)
    session = await office.desk.runner.db.get_session(made.id)
    assert session is not None and await office.desk.says(session, "hello") == "completed"
    await adds(office, session, name)
    return session


async def lands(office: Office, session: SessionSummary) -> Work:
    await office.keeper.look(session.id)
    await office.until(session, lambda work: work.next and work.next.do in ("land", "check"))
    await office.do(session, "land")
    return await office.until(session, lambda work: work.landing is None and "looking" not in work.model_dump_json(), 30)



@pytest.mark.parametrize("passed", [False, True])
@needs_engine
async def test_land(office: Office, passed: bool) -> None:
    commit(office.repo, test_a_py=FILE)
    session = await worker(office, "pears")
    check = "grep -q apples test_a.py" if passed else "grep -q oranges test_a.py"
    await office.keeper.checker.choose(session, [WrittenCheck(command=check)])
    main = commit(office.repo, test_a_py=FILE + added("apples"))
    work = await lands(office, session)
    folder = Path(session.workspace_path)
    assert work.main, work
    places = work.main.solved if passed else work.main.taken_back
    assert [(p.path, p.first_line, p.ours, p.theirs) for p in places] == [("test_a.py", 8, 4, 4)], work
    assert len(work.main.solutions) == 1
    assert "test_a.py, lines 8-11, 12-15" in work.main.solutions[0]
    assert "git show " + places[0].commit[:10] in work.main.solutions[0]
    assert ("Undid" in work.main.solutions[0]) == (not passed)
    assert work.main.solutions[0] in proof_of(Screen(), work.model_dump())
    if passed:
        assert work.why == "in_main"
        picture = await office.keeper.projects.picture(str(office.repo), wait=20)
        assert any(piece.session == session.id and piece.solved == places for piece in picture.pieces)
        assert (office.repo / "test_a.py").read_text() == FILE + added("pears") + added("apples")
    else:
        assert work.why == "clash" and not work.main.solved
        assert git(office.repo, "rev-parse", "main") == main
        assert git(folder, "rev-parse", "HEAD") == places[0].before
        assert (folder / "test_a.py").read_text() == FILE + added("pears")
        facts = await office.keeper.look(session.id)
        assert facts and facts.clash == ["test_a.py"]


@pytest.mark.parametrize("mixed", [False, True])
async def test_all_or_none(tmp_path: Path, mixed: bool) -> None:
    repo = make_repo(tmp_path / "repo")
    root = str(repo)
    commit(repo, test_a_py=FILE, test_b_py=FILE)
    git(repo, "branch", "copy")
    commit(repo, test_a_py=FILE + added("a"), test_b_py=FILE + added("b"))
    git(repo, "switch", "copy")
    before = commit(repo, test_a_py=FILE + added("x"), test_b_py=FILE + added("b" if mixed else "y").replace("json.dumps", "str"))
    journal: list[SolvedPlace] = []

    async def save(places: list[SolvedPlace]) -> None:
        assert git(repo, "rev-parse", "HEAD") == before
        journal.extend(places)

    if mixed:
        with pytest.raises(git_merge.Clash):
            await git_merge.take_in(root, "main", remember=save)
        assert not journal and git(repo, "rev-parse", "HEAD") == before
        return
    await git_merge.take_in(root, "main", remember=save)
    assert [p.path for p in journal] == ["test_a.py", "test_b.py"]
    first = journal[0]
    file = repo / "test_a.py"
    contents = file.read_text()
    file.write_text("Later\n")
    assert not await git_merge.take_back(root, first.commit, first.ref)
    assert file.read_text() == "Later\n"
    file.write_text(contents)
    os.utime(file, (1000, 1000))
    assert await git_merge.take_back(root, first.commit, first.ref)
    assert git(repo, "rev-parse", "HEAD") == before and not git(repo, "status", "--porcelain")


@needs_engine
async def test_recover_journal(office: Office) -> None:
    commit(office.repo, test_a_py=FILE)
    session = await worker(office, "pears")
    folder = Path(session.workspace_path)
    before = commit(folder)
    commit(office.repo, test_a_py=FILE + added("apples"))
    sid = session.id
    await office.keeper.look(sid)
    saved = ""

    async def journal(places: list[SolvedPlace]) -> None:
        nonlocal saved
        record = office.keeper.record_of(sid)
        assert record
        record.pending_solve = places
        await office.keeper.save(sid)
        saved = (await office.desk.runner.db.load_work())[sid]

    await git_merge.take_in(str(folder), "main", remember=journal)
    # Restore only the bytes durable before Git moved the branch.
    recovered = WorkRecord.model_validate_json(saved)
    office.keeper._records[sid] = recovered
    await office.keeper.look(sid)
    assert recovered.solved and recovered.solved == recovered.pending_solve
    recovered.undo_solve = True
    await office.keeper.save(sid)
    archived = (await office.desk.runner.db.load_work())[sid]
    office.keeper._records[sid] = WorkRecord.model_validate_json(archived)
    await office.keeper.look(sid)
    assert git(folder, "rev-parse", "HEAD") == before
    assert (await office.work(session)).main.taken_back == recovered.solved


@needs_engine
async def test_independent_copies(office: Office) -> None:
    commit(office.repo, test_a_py=FILE)
    one, other = await worker(office, "apples"), await worker(office, "pears")
    await office.keeper.look(one.id)
    await office.keeper.look(other.id)
    work = await office.until(one, lambda work: work.clash and work.clash.others)
    assert work.clash and [(o.kind, o.files) for o in work.clash.others] == [("same_file", ["test_a.py"])]
    assert (await office.keeper.clashes.places(one, other.id)).places == []


@needs_engine
async def test_edits_during_checks_are_never_committed(
    office: Office, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    commit(office.repo, test_a_py=FILE)
    session = await worker(office, "pears")
    check = WrittenCheck(command="grep -q oranges test_a.py")
    run = office.keeper.checker.run

    async def edit_during_check(current: SessionSummary, checks: list[ChosenCheck]) -> None:
        # The checker can run in a temporary copy. Someone types in the live one.
        (Path(current.workspace_path) / "later.txt").write_text("later\n")
        await run(current, checks)

    monkeypatch.setattr(office.keeper.checker, "run", edit_during_check)
    await office.keeper.checker.choose(session, [check])
    main = commit(office.repo, test_a_py=FILE + added("apples"))
    work = await lands(office, session)
    folder = Path(session.workspace_path)
    assert git(office.repo, "rev-parse", "main") == main
    assert work.main and work.main.solved and not work.main.taken_back
    assert any("Undo paused" in note for note in work.main.solutions)
    assert git(folder, "status", "--porcelain") == "?? later.txt"
    assert (folder / "later.txt").read_text() == "later\n"
    (folder / "later.txt").rename(tmp_path / "later.txt")
    await office.keeper.look(session.id)
    after = await office.work(session)
    assert after.main and after.main.taken_back == work.main.solved
    assert git(folder, "rev-parse", "HEAD") == work.main.solved[0].before


@pytest.mark.skipif(sys.platform != "win32", reason="Only Git for Windows writes other line ends than it keeps")
async def test_files_as_git_for_windows_writes_them(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    commit(repo, test_a_py=FILE)
    git(repo, "update-index", "--chmod=+x", "test_a.py")
    git(repo, "commit", "-qm", "Can be started")
    git(repo, "branch", "other")
    git(repo, "config", "core.autocrlf", "true")
    commit(repo, test_a_py=(FILE + added("one")).replace("\n", "\r\n"))
    ours = await git_merge.solves(str(repo), repo, repo, ["test_a.py"])
    git(repo, "switch", "-q", "other")
    theirs = commit(repo, test_a_py=(FILE + added("two")).replace("\n", "\r\n"))
    git(repo, "switch", "-q", "main")
    assert b"\r\n" in (repo / "test_a.py").read_bytes()
    found = await git_merge.solves(str(repo), repo, theirs, ["test_a.py"])
    mode, solution = found["test_a.py"]
    assert mode == "100755" and solution.text == FILE + added("one") + added("two")
    assert not ours or ours["test_a.py"][0] == "100755"
