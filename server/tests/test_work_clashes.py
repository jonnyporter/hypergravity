"""Two that change the same lines: how they hear of it, and how an agent sorts it out with main."""

from __future__ import annotations

import shlex
import shutil
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from office import Desk, Office, client, desk, git, make_repo, needs_engine, office, own_surroundings, put  # noqa: F401

from hypergravity_server import words
from hypergravity_server.engine import Engine
from hypergravity_server.git_run import GitProblem
from hypergravity_server.models import SessionSummary, Work
from hypergravity_server.work_checks import WrittenCheck
from hypergravity_server.work_keeper import WorkKeeper


FIX_CLASH_MESSAGE = words.fix_clash_message
# Puts one text where both sides stand.
DECIDE = rf""""{Path(sys.executable).as_posix()}" -c '
import re
from pathlib import Path
file = Path("a.txt")
file.write_text(re.sub(r"^<<<<<<< .*?^>>>>>>> [^\n]*$", "{{}}", file.read_text(), flags=re.S | re.M))
'"""


def folder_of(session: SessionSummary) -> Path:
    return Path(session.workspace_path)


async def changes(office: Office, session: SessionSummary, number: int, text: str) -> None:
    """The agent of the session changes one line of a.txt."""
    folder = folder_of(session)
    await office.step(session, "edit_file", '{"path": "a.txt"}', lambda: put(folder, number, text))


async def named(office: Office, session: SessionSummary, title: str) -> SessionSummary:
    await office.desk.runner.db.update_session(session.id, title=title)
    now = await office.desk.runner.db.get_session(session.id)
    assert now is not None
    return now


def with_whom(work: Work) -> list[tuple[Any, ...]]:
    assert work.clash is not None
    return [(other.title, other.kind, other.files, other.is_main) for other in work.clash.others]


async def two_that_clash(office: Office) -> tuple[SessionSummary, SessionSummary]:
    """Both have a copy, and both change line 5."""
    made = []
    for title in ("Rate limits", "Router"):
        session = await named(office, await office.copy(), title)
        assert await office.desk.says(session, "hello") == "completed"
        await changes(office, session, 5, title)
        made.append(session)
    return made[0], made[1]


async def test_both_hear_of_it_within_ten_seconds(office: Office) -> None:
    one, two = await two_that_clash(office)
    changed = time.monotonic()
    works = [await office.until(session, lambda work: work.clash and work.clash.state == "lines") for session in (one, two)]
    assert time.monotonic() - changed < 10
    assert with_whom(works[0]) == [("Router", "lines", ["a.txt"], False)]
    assert with_whom(works[1]) == [("Rate limits", "lines", ["a.txt"], False)]
    # It holds nobody up. Whoever goes first has no problem.
    for work, other in zip(works, ("Router", "Rate limits"), strict=True):
        assert work.state == "ready" and work.next is not None
        assert (work.next.do, work.next.note) == ("land", words.OTHER_TAKES_IT_IN)

    places = await office.keeper.clashes.places(one, two.id)
    assert [(place.path, place.first, place.second, place.base) for place in places.places] == [
        ("a.txt", ["Rate limits"], ["Router"], ["line 5"])
    ]
    with pytest.raises(GitProblem):
        await office.keeper.clashes.places(one, "nobody")

    # Another name is heard of at once, and after a restart nobody has to look first.
    await named(office, two, "Routes")
    await office.work(two)
    assert with_whom(await office.work(one))[0][0] == "Routes"
    again = WorkKeeper(office.desk.runner, Engine(), office.projects)
    await again.start()
    now = await office.desk.runner.db.get_session(one.id)
    assert now is not None and with_whom(again.with_work(now).work or await office.work(one)) == [("Routes", "lines", ["a.txt"], False)]
    await again.close()

    # A helper that ended before it had compared them makes up for it.
    for session in (one, two):
        record = office.keeper.record_of(session.id)
        assert record is not None
        record.others = []
        await office.keeper.save(session.id)
    late = WorkKeeper(office.desk.runner, Engine(), office.projects)
    await late.start()
    assert late.record_of(one.id).others == []  # type: ignore[union-attr]
    late._look(one.id)
    await office.desk.until(lambda: [other.id for other in late.record_of(one.id).others] == [two.id], "the clash")  # type: ignore[union-attr]
    await late.close()
    office.desk.runner.keeper = office.keeper
    office.keeper.clashes._projects.clear()
    office.keeper._look(one.id)
    await office.until(one, lambda work: work.clash and work.clash.state == "lines")

    # The one that is merged first is out of it, and now main has changed the same lines.
    git(folder_of(two), "commit", "-qam", "Routes")
    git(office.repo, "merge", "-q", "--no-ff", "-m", "Merge routes", git(folder_of(two), "symbolic-ref", "--short", "HEAD"))
    work = await office.until(one, lambda work: work.why == "clash")
    assert (work.state, work.line) == ("needs_you", words.main_changed_same_lines("main", ["a.txt"]))
    assert [step.do for step in (work.next, *work.also) if step] == ["fix_clash", "show_clash"]
    await office.until(one, lambda work: with_whom(work) == [("main", "lines", ["a.txt"], True)])
    assert (await office.keeper.clashes.places(one, None)).places[0].second == ["Router"]


async def test_the_same_file_is_only_a_fact(office: Office) -> None:
    here, copy = await office.desk.session("claude"), await office.copy()
    same_folder = await office.desk.session("claude")
    for session, title, line in ((here, "Here", 2), (copy, "Copy", 18), (same_folder, "There", 10)):
        await named(office, session, title)
        assert await office.desk.says(session, "hello") == "completed"
        await changes(office, session, line, title)
    # A person changes something in the main folder that would clash. That is not the work of a session.
    put(office.repo, 18, "by hand")
    (office.repo / "b.txt").write_text("by hand\n")
    (folder_of(copy) / "b.txt").write_text("by the copy\n")
    work = await office.until(here, lambda work: work.clash and len(work.clash.others) == 2)
    assert sorted(with_whom(work)) == [("Copy", "lines", ["a.txt"], False), ("There", "same_file", ["a.txt"], False)]
    # In the main folder the work is committed, and nothing has to be joined for that.
    assert (work.state, work.next and work.next.do) == ("ready", "commit")
    # The line that clashes is not from the session, but the file is. So nobody can say it more exactly.
    git(office.repo, "checkout", "-q", "a.txt")
    put(office.repo, 2, "Here")
    await office.until(copy, lambda work: with_whom(work) and {other[1] for other in with_whom(work)} == {"same_file"})
    # Whoever is deleted is no longer in the way.
    office.keeper.forget(here.id)
    await office.until(same_folder, lambda work: work.clash and [other.title for other in work.clash.others] == ["Copy"])


async def clashes_with_main(office: Office, text: str = "mine") -> SessionSummary:
    session = await named(office, await office.copy(), "Rate limits")
    assert await office.desk.says(session, "hello") == "completed"
    await changes(office, session, 5, text)
    put(office.repo, 5, "theirs")
    (office.repo / "new.txt").write_text("new in main\n")
    git(office.repo, "add", "-A")
    git(office.repo, "commit", "-qm", "Name the fifth line")
    await office.until(session, lambda work: work.why == "clash")
    return session


def answers(office: Office, monkeypatch: pytest.MonkeyPatch, script: str) -> list[str]:
    """What the stand-in does when it gets the message about a clash. The real message comes back."""
    told: list[str] = []
    place = office.repo.parent / "decide.sh"
    # The agents of the tests know no other programs.
    git_bin = Path(shutil.which("git") or "/usr/bin/git").parent
    # Git Bash writes the folders of its PATH in its own way, and has Git in it already.
    place.write_text(f"PATH={shlex.quote(str(git_bin))}:/usr/bin:/bin\n{script}\n" if sys.platform != "win32" else f"{script}\n")

    def message(*given: Any, **kwargs: Any) -> str:
        told.append(FIX_CLASH_MESSAGE(*given, **kwargs))
        return f"run /bin/sh {place.as_posix()}"

    monkeypatch.setattr(words, "fix_clash_message", message)
    return told


async def sorts_it_out(office: Office, session: SessionSummary) -> None:
    office.desk.seen.events.clear()
    await office.do(session, "fix_clash", why="clash")
    work = await office.until(session, lambda work: work.asks is not None)
    assert work.asks is not None
    await office.do(session, "allow", asks=work.asks.id)
    assert await office.desk.done(session) == "completed"


async def test_an_agent_sorts_it_out(office: Office, monkeypatch: pytest.MonkeyPatch) -> None:
    session = await clashes_with_main(office)
    folder = folder_of(session)
    await office.keeper.checker.choose(session, [WrittenCheck(command="grep -q 'mine and theirs' a.txt")])
    # By itself it would not run. After this it does.
    await office.projects.change(str(office.repo), checks_by_itself=False)
    told = answers(office, monkeypatch, f"grep -cE '^(<{{7}}|[|]{{7}}|>{{7}}) ' a.txt > seen.txt; {DECIDE.format('mine and theirs')}")
    await sorts_it_out(office, session)
    assert "`a.txt`" in told[0] and "- Name the fifth line" in told[0] and "main" in told[0]
    # Both sides stood in the file, with what they came from.
    assert (folder / "seen.txt").read_text().strip() == "3"

    work = await office.until(session, lambda work: work.why == "checked", 20)
    assert work.next is not None and work.next.do == "land" and work.main is not None and work.main.behind == 0
    assert "mine and theirs" in (folder / "a.txt").read_text() and (folder / "new.txt").exists()
    assert git(folder, "status", "--porcelain") == ""
    assert git(folder, "log", "-1", "--format=%P").count(" ") == 1, "It is a merge."
    assert "Conflicts" not in git(folder, "log", "-1", "--format=%B")
    # What came from main is not its work.
    assert work.changes is not None and work.changes.files == 2 and with_whom(work) == []


async def test_as_long_as_marks_are_left_it_needs_a_person(office: Office, monkeypatch: pytest.MonkeyPatch) -> None:
    session = await clashes_with_main(office)
    folder = folder_of(session)
    # It gives up. Nothing is lost, and both sides can still be looked at.
    answers(office, monkeypatch, "echo no > notes.txt")
    await sorts_it_out(office, session)
    work = await office.settled(session)
    assert (work.state, work.why, work.line) == ("needs_you", "clash", words.main_changed_same_lines("main", ["a.txt"]))
    assert (await office.keeper.clashes.places(session, None)).places[0].first == ["mine"]

    # Next time it commits the marks. That does not count as sorted out either.
    told = answers(office, monkeypatch, "git add -A; git commit -q --no-edit")
    await sorts_it_out(office, session)
    assert "`a.txt`" in told[0]
    assert git(folder, "log", "-1", "--format=%P").count(" ") == 1
    assert (await office.settled(session)).why == "clash"

    told = answers(office, monkeypatch, DECIDE.format("both"))
    await sorts_it_out(office, session)
    assert "`a.txt`" in told[0]
    work = await office.until(session, lambda work: work.state == "ready")
    assert work.next is not None and work.next.do == "land" and "both" in (folder / "a.txt").read_text()


async def test_files_without_lines(office: Office, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("gone.txt", "kept.txt", "picture.bin"):
        (office.repo / name).write_bytes(b"\0old" if name == "picture.bin" else b"old\n")
    git(office.repo, "add", "-A")
    git(office.repo, "commit", "-qm", "More files")
    session = await office.copy()
    folder = folder_of(session)
    assert await office.desk.says(session, "hello") == "completed"
    (folder / "gone.txt").unlink()
    (folder / "kept.txt").write_text("mine\n")
    (folder / "picture.bin").write_bytes(b"\0mine")
    (office.repo / "gone.txt").write_text("theirs\n")
    (office.repo / "kept.txt").unlink()
    (office.repo / "picture.bin").write_bytes(b"\0theirs")
    git(office.repo, "add", "-A")
    git(office.repo, "commit", "-qm", "Tidy up")
    await office.until(session, lambda work: work.why == "clash")
    assert sorted((await office.keeper.clashes.places(session, None)).whole_files) == ["gone.txt", "kept.txt", "picture.bin"]

    told = answers(office, monkeypatch, "git show MERGE_HEAD:picture.bin > picture.bin; rm kept.txt")
    await sorts_it_out(office, session)
    for path, how in (("gone.txt", "deleted_here"), ("kept.txt", "deleted_there"), ("picture.bin", "whole")):
        assert words.disputed_file(path, how, "main") in told[0]
    work = await office.until(session, lambda work: work.why != "clash" and work.state != "working")
    # It took the picture and the deletion from main, and kept the changed file that it had deleted before.
    assert not (folder / "kept.txt").exists() and (folder / "picture.bin").read_bytes() == b"\0theirs"
    assert git(folder, "status", "--porcelain") == "" and work.why in ("in_main", "answered", "no_checks")


async def test_nothing_to_decide_after_all(office: Office) -> None:
    session = await clashes_with_main(office)
    # Main takes it back, and nobody has looked since.
    git(office.repo, "revert", "--no-edit", "HEAD")
    said = len(await office.desk.messages(session))
    await office.keeper.clashes.fix(session)
    work = await office.until(session, lambda work: work.state == "ready")
    assert work.main is not None and work.main.behind == 0 and len(await office.desk.messages(session)) == said


async def test_a_shared_folder_on_a_branch(office: Office, monkeypatch: pytest.MonkeyPatch) -> None:
    """Only its own files are committed. What a person has open there stays open."""
    git(office.repo, "switch", "-qc", "feature")
    session = await office.desk.session("claude")
    assert await office.desk.says(session, "hello") == "completed"
    await changes(office, session, 5, "mine")
    (office.repo / "b.txt").write_text("by hand\n")
    main = office.repo.parent / "main"
    git(office.repo, "worktree", "add", "-q", str(main), "main")
    put(main, 5, "theirs")
    git(main, "commit", "-qam", "Name the fifth line")
    await office.until(session, lambda work: work.why == "clash")
    answers(office, monkeypatch, DECIDE.format("both"))
    await sorts_it_out(office, session)
    work = await office.until(session, lambda work: work.state == "ready")
    assert work.next is not None and work.next.do == "land"
    assert git(office.repo, "status", "--porcelain") == "M b.txt" and "both" in git(office.repo, "show", "HEAD:a.txt")


@needs_engine
def test_the_route(client: TestClient, tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "plums")
    session = client.post("/api/sessions", json={"workspace_path": str(repo), "own_copy": True}).json()
    place = f"/api/sessions/{session['id']}"
    # Nothing is known about it yet, so there is nothing to compare.
    assert client.get(f"{place}/clash").status_code == 409
    assert client.post(f"{place}/fix", json={"what": "clash"}).status_code == 409


async def test_fix_and_conclude_pass_approved_hooks_and_scrub_titles_without_goals(
    office: Office, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hashlib

    from hypergravity_server import git_work

    env_secret = "papaya_secret_commit_77"
    api_secret = "sk-9876543210fedcba987654"
    (office.repo / ".env").write_text(f"API_SECRET={env_secret}\n")
    (office.repo / ".gitignore").write_text("build/\n.env\n")
    git(office.repo, "add", ".gitignore")
    git(office.repo, "commit", "-qm", "Ignore env")

    # Configure executable pre-commit and pre-merge-commit hooks via core.hooksPath.
    hooks_dir = office.repo / ".githooks"
    hooks_dir.mkdir()
    marker = office.repo / "hook.log"
    approved: dict[str, str] = {}
    for name in ("pre-commit", "pre-merge-commit"):
        script = f"#!/bin/sh\necho {name} >> {marker.as_posix()}\n".encode()
        path = hooks_dir / name
        path.write_bytes(script)
        path.chmod(0o755)
        approved[name] = hashlib.sha256(script).hexdigest()
    git(office.repo, "config", "core.hooksPath", str(hooks_dir))

    session = await named(office, await office.copy(), "Rate limits")
    assert await office.desk.says(session, "hello") == "completed"
    await changes(office, session, 5, "mine")
    put(office.repo, 5, "theirs")
    git(office.repo, "add", "a.txt")
    git(office.repo, "commit", "-qm", f"Fix {env_secret} API_KEY={api_secret}")
    await office.until(session, lambda work: work.why == "clash")
    office.desk.runner.nets._of.clear()

    # Unapproved hooks still block fix().
    with pytest.raises(git_work.HookApprovalNeeded):
        await office.keeper.clashes.fix(session)

    # Approved hooks run during fix() and conclude(), and titles are scrubbed even when goals is None.
    await office.projects.change(str(office.repo), approved_hooks=approved)
    captured: list[str] = []

    async def capture_msg(session_id: str, content: str, **kwargs: Any) -> None:
        captured.append(content)

    monkeypatch.setattr(office.desk.runner, "handle_user_message", capture_msg)
    await office.keeper.clashes.fix(session)
    assert len(captured) == 1
    assert env_secret not in captured[0] and api_secret not in captured[0]
    ran = marker.read_text().splitlines()
    assert "pre-commit" in ran

    folder = folder_of(session)
    import re

    (folder / "a.txt").write_text(
        re.sub(r"(?ms)^<<<<<<< .*?^>>>>>>> [^\n]*", "both", (folder / "a.txt").read_text())
    )
    marker.unlink()
    await office.keeper.clashes.conclude(session.id)
    assert (git(folder, "status", "--porcelain")) == ""
    assert git(folder, "log", "-1", "--format=%P").count(" ") == 1
    # Finishing a conflicted merge with `git commit` runs pre-commit, not pre-merge-commit.
    assert "pre-commit" in marker.read_text().splitlines()


async def test_fix_refuses_to_commit_excluded_parts(office: Office) -> None:
    session = await clashes_with_main(office)
    folder = folder_of(session)
    record = office.keeper.record_of(session.id)
    assert record is not None
    record.excluded_parts = {"a.txt": ["h1"]}
    before_head = git(folder, "rev-parse", "HEAD")
    before_status = git(folder, "status", "--porcelain")

    with pytest.raises(GitProblem, match="left out"):
        await office.keeper.clashes.fix(session)

    assert git(folder, "rev-parse", "HEAD") == before_head
    assert git(folder, "status", "--porcelain") == before_status
    assert "mine" in (folder / "a.txt").read_text()


@pytest.mark.parametrize("other", ["rename", "delete", "folder", "link", "mode"])
async def test_unmarked_clash_waits_for_a_decision(tmp_path: Path, other: str) -> None:
    from hypergravity_server import git_merge

    repo = make_repo(tmp_path / "repo")
    git(repo, "branch", "copy")
    if other == "rename":
        git(repo, "mv", "a.txt", "theirs")
    elif other == "delete":
        git(repo, "rm", "a.txt")
    elif other == "folder":
        (repo / "mine").mkdir()
        (repo / "mine/child").write_text("child")
    elif other == "link":
        (repo / "mine").symlink_to("b.txt")
    else:
        (repo / "mine").write_text("same")
        (repo / "mine").chmod(0o755)
    git(repo, "add", "-A")
    if other == "mode":
        git(repo, "update-index", "--chmod=+x", "mine")  # The disk of Windows cannot say it.
    git(repo, "commit", "-qm", "Theirs")
    git(repo, "switch", "copy")
    if other in ("rename", "delete"):
        git(repo, "mv", "a.txt", "mine")
    else:
        (repo / "mine").write_text("same")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Mine")
    before = git(repo, "rev-parse", "HEAD")
    paths = {item.path for item in await git_merge.begin_merge(str(repo), "main")}
    assert paths and git(repo, "rev-parse", "HEAD") == before
    assert paths == set(git(repo, "diff", "--name-only", "--diff-filter=U").splitlines())
    if other == "rename":
        assert {"mine", "theirs"} <= paths
        (repo / "theirs").unlink()
    assert await git_merge.conclude_merge(str(repo))
    assert git(repo, "status", "--porcelain") == ""
    if other == "rename":
        assert git(repo, "ls-tree", "--name-only", "HEAD", "mine", "theirs") == "mine"


async def test_directory_choice_alongside_marks(tmp_path: Path) -> None:
    from hypergravity_server import git_merge

    repo = make_repo(tmp_path / "repo")
    (repo / "lib").mkdir()
    git(repo, "mv", "a.txt", "lib/a.txt")
    git(repo, "commit", "-qm", "Move a")
    git(repo, "branch", "copy")
    git(repo, "mv", "lib/a.txt", "a.txt")
    (repo / "shared").write_text("theirs")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Move back")
    git(repo, "switch", "copy")
    git(repo, "mv", "b.txt", "lib/b.txt")
    (repo / "shared").write_text("mine")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Move b")
    choices = await git_merge.begin_merge(str(repo), "main")
    # Git 2.41 also marks the file as undecided in the index. Newer ones only say so.
    is_marked = "b.txt" in git(repo, "diff", "--name-only", "--diff-filter=U").splitlines()
    assert {item.path for item in choices} == {"shared", "b.txt"} | (set() if is_marked else {"lib/b.txt"})
