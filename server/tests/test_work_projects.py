"""A whole project with the real engine: what is on its way, what runs, and what was chosen."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from office import Desk, Office, client, desk, git, make_repo, needs_engine, office, own_surroundings, put  # noqa: F401

from hypergravity_server import words
from hypergravity_server.engine import EngineProblem
from hypergravity_server.models import SessionSummary
from hypergravity_server.work import Facts
from hypergravity_server.work_checks import WrittenCheck
from hypergravity_server.work_projects import ProjectChange, ProjectPicture, StopRequest
from hypergravity_server.work_steps import StepRefused

# Ends by itself when the tests are cut off: as soon as the folder is gone, or after two minutes.
SERVER = """
import os, socket, sys, time
s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen()
open("port", "w").write(str(s.getsockname()[1]))
end = time.time() + 120
while time.time() < end and os.path.exists("port"): time.sleep(0.2)
"""


@pytest.fixture
def serve() -> Iterator[Callable[[Path], int]]:
    """Starts a server in a folder, and says on which port."""
    started: list[subprocess.Popen[bytes]] = []

    def serve(folder: Path) -> int:
        (folder / "build").mkdir(exist_ok=True)
        started.append(subprocess.Popen([sys.executable, "-c", SERVER], cwd=folder / "build"))
        end = time.monotonic() + 10
        while time.monotonic() < end:
            if (port := folder / "build" / "port").exists() and port.read_text():
                return int(port.read_text())
            time.sleep(0.05)
        raise AssertionError("The server did not start")

    yield serve
    for process in started:
        process.kill()
        process.wait()


async def looked(office: Office, *, path: str | None = None, has: Callable[[ProjectPicture], Any] = bool) -> ProjectPicture:  # noqa: F811
    """The picture once everything in it is known. After a change the last one stands for a moment."""
    end = time.monotonic() + 60
    while time.monotonic() < end:
        picture = await office.keeper.projects.picture(path or str(office.repo))
        if not picture.is_looking and has(picture):
            return picture
        await asyncio.sleep(0.05)
    raise AssertionError("It is still looked at")


async def changed(office: Office, title: str, line: int | None) -> SessionSummary:  # noqa: F811
    """A session that has changed this line in its own copy, or without a line made a new file in the main folder."""
    session = await office.copy() if line else await office.desk.session("claude")
    folder, file = Path(session.workspace_path), "a.txt" if line else "hand.txt"
    await office.desk.runner.db.update_session(session.id, title=title)
    assert await office.desk.says(session, "hello") == "completed"
    change = (lambda: put(folder, line, title)) if line else (lambda: (folder / file).write_text(title))
    await office.step(session, "edit_file", f'{{"path": "{file}"}}', change)
    await office.until(session, lambda work: work.next)
    return session


async def test_everything_in_a_project(office: Office) -> None:  # noqa: F811
    first = await looked(office)
    assert first.headline == words.everything_is_in("main") and first.detail == words.arrived_this_week(1, "main")
    assert [(piece.title, piece.kind, piece.stage) for piece in first.pieces] == [("First", "direct", "landed")]

    limits, router = await changed(office, "Rate limits", 5), await changed(office, "Router", 5)
    put(office.repo, 18, "stashed")
    git(office.repo, "stash", "-q")
    by_hand = await changed(office, "By hand", None)
    # Seen from the copy it is the same project.
    picture = await looked(office, path=limits.workspace_path, has=lambda picture: len(picture.pieces) > 3)
    assert (picture.path, picture.name, picture.target, picture.has_git) == (str(office.repo), "project", "main", True)
    assert picture.headline == words.on_their_way(3, 0, "main") and picture.looked_at
    pieces = {piece.title: piece for piece in picture.pieces}
    assert {piece.session for piece in picture.pieces} == {limits.id, router.id, by_hand.id, None}
    assert (pieces["Rate limits"].stage, pieces["Rate limits"].note) == ("working", words.piece_is_open(1))
    clash = pieces["Rate limits"].clash
    assert clash is not None and (clash.piece, clash.title, clash.files) == (pieces["Router"].id, "Router", ["a.txt"])
    stash = pieces[words.stash_on("main")]
    assert (stash.kind, stash.note, stash.lies_around, stash.session) == ("stash", words.ONLY_IN_STASH, True, None)
    assert not any(pieces[title].lies_around for title in ("Rate limits", "Router", "By hand", "First"))

    # Once it is in main, only its copy lies around. The picture is a new one after any commit.
    await office.do(limits, "land")
    await office.until(limits, lambda work: work.why == "in_main")
    picture = await looked(office, has=lambda picture: any(piece.stage == "landed" and piece.session == limits.id for piece in picture.pieces))
    done = next(piece for piece in picture.pieces if piece.session == limits.id)
    assert (done.stage, done.note, done.lies_around, bool(done.landed_at)) == ("landed", words.piece_arrived("main"), True, True)
    await office.do(limits, "clean_up")
    picture = await looked(office, has=lambda picture: not any(piece.folder == limits.workspace_path for piece in picture.pieces))
    done = next(piece for piece in picture.pieces if piece.session == limits.id)
    assert (done.kind, done.title, done.lies_around) == ("branch", "Rate limits", False)

    full = await office.keeper.projects.piece(str(office.repo), done.id)
    assert [commit.title for commit in full.commits] == ["Rate limits"] and full.landed_by is not None and full.state == "arrived"
    with pytest.raises(EngineProblem):
        await office.keeper.projects.piece(str(office.repo), "branch:nowhere")


async def test_which_lines_are_lost(office: Office) -> None:  # noqa: F811
    session = await changed(office, "Rate limits", 5)
    folder = Path(session.workspace_path)
    git(folder, "commit", "-qam", "Limit the rate")
    git(office.repo, "merge", "-q", "--no-ff", "--no-commit", git(folder, "symbolic-ref", "--short", "HEAD"))
    git(office.repo, "checkout", "-q", "HEAD", "--", "a.txt")
    git(office.repo, "commit", "-qm", "Merge it wrongly")
    picture = await looked(office, has=lambda picture: picture.pieces[0].stage == "lost")
    piece = picture.pieces[0]
    assert picture.headline == words.on_their_way(1, 1, "main")
    assert (piece.session, piece.stage, piece.note) == (session.id, "lost", words.piece_is_lost(1, 1))
    full = await office.keeper.projects.piece(str(office.repo), piece.id)
    assert [(lost.path, lost.line, lost.lines) for lost in full.lost] == [("a.txt", 5, ["Rate limits"])]
    assert full.lost[0].lost_in is not None and full.lost[0].lost_in.title == "Merge it wrongly"
    # The same from the state of the session.
    work = await office.until(session, lambda work: work.why == "lost")
    assert work.main is not None and work.main.piece
    full = await office.keeper.projects.piece(session.workspace_path, work.main.piece)
    assert [lost.lines for lost in full.lost] == [["Rate limits"]]


async def test_what_is_chosen(office: Office) -> None:  # noqa: F811
    (office.repo / "package.json").write_text('{"scripts": {"test": "true", "lint": "true"}}')
    session = await changed(office, "Rate limits", 5)
    projects, path = office.keeper.projects, str(office.repo)
    await office.keeper.always_allow(session.id, "npm test")
    await office.keeper.always_allow(session.id, "ls")
    before = await looked(office)
    assert before.always_allowed == ["npm test", "ls"] and before.lands_by == "merge" and not before.takes_requests
    assert office.keeper.is_always_allowed(session, "ls")
    assert set(before.allowed_since) == {"npm test", "ls"}
    npm = next(check for check in before.checks if check.command == "npm test")
    assert not any(check.is_chosen for check in before.checks)

    change = ProjectChange(checks=[npm.id, WrittenCheck(command="true", name="Nothing")], no_longer_allowed=["ls", "rm"])
    after = await projects.change(path, change)
    assert not office.keeper.is_always_allowed(session, "ls")
    assert after.allowed_since == {"npm test": before.allowed_since["npm test"]}
    assert {check.name for check in after.checks if check.is_chosen} == {npm.name, "Nothing"} and after.always_allowed == ["npm test"]
    # A session in a copy has the same ones.
    listed = (await office.keeper.checker.listed(session)).checks
    assert {check.id for check in listed if check.is_chosen} == {check.id for check in after.checks if check.is_chosen}
    after = await projects.change(session.workspace_path, ProjectChange(checks_by_itself=False, lands_by="pull_request"))
    assert (after.checks_by_itself, after.lands_by) == (False, "pull_request") and len(after.checks) == 3
    assert office.projects.of(path).lands_by == "pull_request"


async def test_what_runs(office: Office, serve: Callable[[Path], int]) -> None:  # noqa: F811
    session = await changed(office, "Rate limits", 5)
    folder = Path(session.workspace_path)
    ports = {serve(folder): session.id, serve(office.repo): None}
    found = {program.ports[0]: program for program in await office.keeper.projects.running() if program.ports}
    assert {port: program.session for port, program in found.items()} == ports
    assert all(program.project == str(office.repo) and program.memory and program.note is None for program in found.values())
    assert {program.pid for program in (await looked(office)).programs} == {program.pid for program in found.values()}

    # Its copy stays while something runs there.
    await office.do(session, "land")
    await office.until(session, lambda work: work.why == "in_main")
    mine = next(program for program in found.values() if program.session)
    with pytest.raises(StepRefused, match=str(mine.ports[0])):
        await office.do(session, "clean_up")
    assert folder.exists()
    stop = StopRequest(pid=mine.pid, started_at=mine.started_at)
    answer = await office.keeper.projects.stop(stop)
    assert answer.has_ended and answer.line == words.has_ended(mine.name, mine.ports)
    assert (await office.keeper.projects.stop(stop)).line == words.HAD_ENDED
    assert [program.session for program in await office.keeper.projects.running()] == [None]
    await office.do(session, "clean_up")
    assert not folder.exists()


async def test_without_git_and_without_commits(office: Office, tmp_path: Path) -> None:  # noqa: F811
    plain, new = tmp_path / "plain", tmp_path / "new"
    plain.mkdir(), new.mkdir()
    git(new, "init", "-q")
    pictures = [await office.keeper.projects.picture(str(folder)) for folder in (plain, new)]
    assert [(picture.headline, picture.has_git, picture.is_looking) for picture in pictures] == [
        (words.NO_GIT_HERE, False, False), (words.NOTHING_COMMITTED_HERE, True, False)
    ]  # fmt: skip


@needs_engine
def test_running_scan_failure_is_not_an_empty_list(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "Äpfel und Birnen")
    client.post("/api/sessions", json={"workspace_path": str(repo)}).raise_for_status()

    async def cannot_scan(projects: list[str] | None = None) -> None:
        raise EngineProblem("Could not list running programs.")

    monkeypatch.setattr(client.app.state.work.projects, "running_strict", cannot_scan)
    failed = client.get("/api/running")
    assert failed.status_code == 409
    assert failed.json()["detail"] == "Could not list running programs."
    picture = client.get("/api/project", params={"path": str(repo)})
    assert picture.status_code == 200
    assert picture.json()["running_problem"] == failed.json()["detail"]
    assert picture.json()["has_git"]


def test_saved_views(client: TestClient, tmp_path: Path) -> None:  # noqa: F811
    repo = make_repo(tmp_path / "views")
    client.post("/api/sessions", json={"workspace_path": str(repo), "own_copy": False})
    path = {"path": str(repo)}
    issue = {"scope": "issues", "query": "update"}
    review = {"scope": "review", "query": "fix"}
    for item in (issue, review, review):
        answer = client.patch("/api/project", params=path, json={"save_view": item})
        assert answer.status_code == 200, answer.text
    assert client.get("/api/project", params=path).json()["saved_views"] == [review, issue]
    result = client.patch("/api/project", params=path, json={"forget_view": review})
    assert result.json()["saved_views"] == [issue]
    (repo / ".env").write_text("SERVICE_TOKEN=not-for-a-filter-123456789\n")
    secret = {"scope": "issues", "query": "not-for-a-filter-123456789"}
    result = client.patch("/api/project", params=path, json={"save_view": secret})
    assert result.status_code == 409 and secret["query"] not in result.text
    assert client.get("/api/project", params=path).json()["saved_views"] == [issue]


def test_the_routes(client: TestClient, tmp_path: Path) -> None:  # noqa: F811
    repo, other = make_repo(tmp_path / "plums"), make_repo(tmp_path / "pears")
    for folder, copy in ((repo, True), (repo, False), (other, False)):
        client.post("/api/sessions", json={"workspace_path": str(folder), "own_copy": copy})
    listed = client.get("/api/projects").json()["projects"]
    assert [(row["name"], row["path"], row["done"]) for row in listed] == [("pears", str(other), 1), ("plums", str(repo), 2)]

    def picture() -> dict[str, Any]:
        while (answer := client.get("/api/project", params={"path": str(repo)})).json()["is_looking"]:
            pass
        assert answer.status_code == 200
        return answer.json()

    first = picture()
    assert first["headline"] == words.everything_is_in("main") and first["checks_by_itself"] is True
    piece = client.get("/api/project/piece", params={"path": str(repo), "id": first["pieces"][0]["id"]}).json()
    assert [commit["title"] for commit in piece["commits"]] == ["First"] and piece["lost"] == []
    changed = client.patch("/api/project", params={"path": str(repo)}, json={"checks_by_itself": False})
    assert changed.json()["checks_by_itself"] is False
    assert client.get("/api/running").json() == {"programs": []}
    stopped = client.post("/api/running/stop", json={"pid": 1, "started_at": "2026-12-25T10:00:00.000000Z"})
    assert stopped.json() == {"has_ended": True, "line": words.HAD_ENDED}
    assert client.get("/api/project", params={"path": str(tmp_path / "gone")}).status_code == 404
    assert client.get("/api/project/piece", params={"path": str(repo), "id": "nothing"}).status_code == 409
    assert client.patch("/api/project", params={"path": str(repo)}, json={"checks": ["nothing"]}).status_code == 409


async def test_a_slow_look_keeps_nobody_waiting(office: Office, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    engine, asked, goes_on = office.keeper.projects._engine, [], asyncio.Event()
    real = engine.ask

    async def slow(what: str, **given: Any) -> dict[str, Any]:
        if what == "project":
            asked.append(given["path"])
            await goes_on.wait()
        return await real(what, **given)

    monkeypatch.setattr(engine, "ask", slow)
    first = await office.keeper.projects.picture(str(office.repo), wait=0.1)
    assert (first.is_looking, first.headline, first.pieces) == (True, words.LOOKS_AT_PROJECT, [])
    goes_on.set()
    await looked(office)
    # Nothing has changed, so what is known is good for a while.
    for _ in range(3):
        assert not (await office.keeper.projects.picture(str(office.repo))).is_looking
    assert len(asked) == 1
    git(office.repo, "commit", "-q", "--allow-empty", "-m", "Next")
    goes_on.clear()
    seen = office.keeper.projects._seen[str(office.repo)]
    # In a project that takes long it is not looked at all the time.
    seen.took, seen.ended = 60, time.monotonic()
    assert not (await office.keeper.projects.picture(str(office.repo), wait=0)).is_looking
    seen.took = 0
    again = await office.keeper.projects.picture(str(office.repo), wait=0)
    assert again.is_looking and len(again.pieces) == 1, "what was seen before is there until then"
    goes_on.set()
    assert len((await looked(office)).pieces) == 2 and len(asked) == 2


async def test_web_pages_and_main_clash(office: Office, tmp_path: Path) -> None:  # noqa: F811
    plain = tmp_path / "plain-site"
    plain.mkdir()
    (plain / "index.html").write_text("<h1>Home</h1>")
    (plain / "about.html").write_text("<h1>About</h1>")
    (plain / "Docs.html").write_text("<h1>Docs</h1>")
    (plain / ".hidden.html").write_text("<h1>Hidden</h1>")
    (plain / "notes.txt").write_text("not html")
    (plain / "sub").mkdir()
    (plain / "sub" / "nested.html").write_text("<h1>Nested</h1>")
    (plain / "link.html").symlink_to(plain / "about.html")

    plain_picture = await office.keeper.projects.picture(str(plain))
    assert not plain_picture.has_git
    assert plain_picture.web_pages == ["index.html", "about.html", "Docs.html"]

    clashing = await changed(office, "Clashing", 5)
    clean = await changed(office, "Clean", 12)
    put(office.repo, 5, "from main")
    git(office.repo, "commit", "-qam", "Main edits line 5")
    await office.until(clashing, lambda work: work.why == "clash")

    picture = await looked(office, has=lambda p: any(piece.main_clash for piece in p.pieces))
    by_session = {piece.session: piece for piece in picture.pieces if piece.session}
    assert by_session[clashing.id].main_clash == ["a.txt"]
    assert by_session[clean.id].main_clash == []


async def test_main_clash_checks_target_and_piece_kind(office: Office) -> None:  # noqa: F811
    other_target = await office.copy()
    rec_other = office.keeper.record_of(other_target.id)
    assert rec_other is not None
    rec_other.facts = Facts(branch="feature-dev", target="develop", clash=["router.py"])

    stash_match = await office.desk.session("claude")
    await office.keeper.created(stash_match)
    rec_stash = office.keeper.record_of(stash_match.id)
    assert rec_stash is not None
    rec_stash.touched = []
    rec_stash.facts = Facts(branch="feature-stash", target="main", clash=["a.txt"])

    matching = await office.copy()
    rec_match = office.keeper.record_of(matching.id)
    assert rec_match is not None
    rec_match.facts = Facts(branch="feature-main", target="main", clash=["a.txt"])

    def entry(id: str, kind: str, *, folder: str | None = None, branch: str | None = None) -> dict[str, Any]:
        return {
            "id": id, "kind": kind, "stage": "working", "folder": folder, "branch": branch,
            "commits": 0, "open_files": 1, "lost_lines": 0, "lost_files": 0,
            "changed_later": False, "is_complete": True,
        }

    pieces = office.keeper.projects._pieces(
        str(office.repo),
        {
            "target": "main",
            "pieces": [
                entry(f"worktree:{other_target.workspace_path}", "folder", folder=other_target.workspace_path, branch="feature-dev"),
                entry("stash:0", "stash", branch="feature-stash"),
                entry(f"worktree:{matching.workspace_path}", "folder", folder=matching.workspace_path, branch="feature-main"),
            ],
        },
    )
    by_id = {piece.id: piece for piece in pieces}
    assert by_id[f"worktree:{other_target.workspace_path}"].main_clash == []
    assert by_id["stash:0"].session == stash_match.id
    assert by_id["stash:0"].main_clash == []
    assert by_id[f"worktree:{matching.workspace_path}"].main_clash == ["a.txt"]


@pytest.mark.parametrize(
    ("kind", "cli", "remote", "script_body", "chosen_account", "expected_signed_in", "expected_accounts"),
    [
        (
            "github",
            "gh",
            "https://github.com/org/repo.git",
            'echo "github.com"; echo "  ✓ Logged in to github.com account alice (keyring)"; echo "  ✓ Logged in to github.com account bob (keyring)"',
            "bob",
            True,
            ["alice", "bob"],
        ),
        (
            "gitlab",
            "glab",
            "https://gitlab.com/org/repo.git",
            'echo "gitlab.com" >&2; echo "  ✓ Logged in to gitlab.com as sam (/tmp/cfg)" >&2',
            None,
            True,
            ["sam"],
        ),
        (
            "forgejo",
            "tea",
            "https://codeberg.org/org/repo.git",
            'echo \'[{"name":"cb","url":"https://codeberg.org","user":"eva"},{"name":"other","url":"https://gitea.example","user":"nope"}]\'',
            None,
            True,
            ["eva"],
        ),
        (
            "github",
            "gh",
            "https://github.com/org/repo.git",
            "exit 1",
            "saved",
            False,
            ["saved"],
        ),
        (
            "forgejo",
            "tea",
            "https://codeberg.org/org/repo.git",
            'echo "not json"',
            None,
            False,
            [],
        ),
    ],
)
async def test_host_discovers_signed_in_accounts_for_all_hosts(  # noqa: F811
    office: Office,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    cli: str,
    remote: str,
    script_body: str,
    chosen_account: str | None,
    expected_signed_in: bool,
    expected_accounts: list[str],
) -> None:
    from hypergravity_server import git_run, work_projects

    programs = tmp_path / "bin"
    programs.mkdir()
    tool = programs / cli
    tool.write_text(f"#!/bin/sh\n{script_body}\n")
    tool.chmod(0o755)

    async def fake_path() -> str:
        git_bin = Path(shutil.which("git") or "/usr/bin/git").parent
        return f"{programs}:{git_bin}:/usr/bin:/bin"

    monkeypatch.setattr(work_projects, "search_path", fake_path)
    monkeypatch.setattr(git_run, "search_path", fake_path)
    git(office.repo, "remote", "add", "origin", remote)
    if chosen_account is not None:
        await office.projects.change(str(office.repo), host_account=chosen_account)
    picture = await office.keeper.projects.picture(str(office.repo), wait=0)
    assert picture.host.kind == kind
    assert picture.host.cli == cli
    assert picture.host.signed_in is expected_signed_in
    assert picture.host.account == chosen_account
    assert picture.host.accounts == expected_accounts


def test_only_the_mac_can_change_cleanup_hooks_and_accounts(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "apples")
    monkeypatch.setattr("hypergravity_server.local_api.is_this_mac", lambda _: False)
    for change in (
        {"auto_trash_hours": None}, {"strip_agent_names": True}, {"host_kind": "gitlab"},
        {"host_account": None}, {"revoke_hooks": "all"}, {"repos": []},
    ):
        answer = client.patch("/api/project", params={"path": str(repo)}, json=change)
        assert answer.status_code == 403, answer.text


async def test_failed_rescan_cannot_claim_everything_arrived(office: Office, monkeypatch: pytest.MonkeyPatch) -> None:
    first = await looked(office)
    assert first.headline == words.everything_is_in("main")
    projects = office.keeper.projects

    async def failed(what: str, **given: Any) -> dict[str, Any]:
        raise EngineProblem("scan failed")

    monkeypatch.setattr(projects._engine, "ask", failed)
    projects._seen[str(office.repo)].ended = 0
    result = await projects.picture(str(office.repo))
    assert not result.is_complete
    assert result.headline == words.LOOKS_AT_NOTHING
    assert result.detail == "scan failed"
