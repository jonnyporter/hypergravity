"""Work without a project: a folder of its own that a person recognises, and nothing left where nothing was made."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from office import client, git, own_surroundings  # noqa: F401
from test_agents import Desk, desk  # noqa: F401

from hypergravity_server import git_run, no_project, words
from hypergravity_server.files.rules import FOR_AGENTS, WITHOUT_PROJECT
from hypergravity_server.models import SessionSummary
from hypergravity_server.work_details import project_name

TODAY = date(2026, 12, 27)


@pytest.fixture(autouse=True)
def nobodys_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "home").mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


@pytest.mark.parametrize(("said", "name"), [
    ("letter to my landlord", "2026-12-27 Letter to my landlord"),
    ("  \n\nWhat’s a good name for a cat?\nShort please", "2026-12-27 Whats a good name for a cat"),
    ("Sort /Users/sam/Desktop/a b.txt, ~/x and https://example.com/a by date", "2026-12-27 Sort b txt and by date"),
    ("ask @claude: 12 + 30?", "2026-12-27 Ask 12 30"),
    ("one two three four five six seven eight nine", "2026-12-27 One two three four five six seven"),
    ("Donaudampfschifffahrtsgesellschaft Kapitänsmützenabzeichen", "2026-12-27 Donaudampfschifffahrtsgesellschaft"),
    ("我想写一封信给我的房东告诉他厨房里的水龙头坏了而且一直在漏水希望他能尽快派人来修理谢谢您的帮助与理解", "2026-12-27 我想写一封信给我的房东告诉他厨房里的水龙头坏了而"),
    ("🎉 !!! ...", "2026-12-27"),
    ("../../etc/passwd", "2026-12-27"),
    (".hidden --flag", "2026-12-27 Hidden flag"),
    ("", "2026-12-27"),
])
def test_a_folder_says_when_and_what(said: str, name: str) -> None:
    assert no_project.name_for(said, TODAY) == name
    assert len(no_project.name_for(said, TODAY).encode()) < 200


def begin(client: TestClient, said: str = "Letter to my landlord", **more: Any) -> dict[str, Any]:  # noqa: F811
    reply = client.post("/api/sessions", json={"workspace_path": no_project.WORK, "first_words": said, **more})
    assert reply.status_code == 200, reply.text
    return reply.json()


def test_work_without_a_project_can_write_in_every_mode(client: TestClient, tmp_path: Path) -> None:  # noqa: F811
    assert client.get("/api/status").json()["work_without_project"] is True
    home = tmp_path / "home" / "Hypergravity"
    assert not home.exists()
    for number, mode in enumerate(("ask", "plan", "agent", "auto"), start=1):
        made = begin(client, agent_mode=mode)
        assert (made["agent_mode"], made["sandbox_policy"], made["without_project"]) == (mode, "workspace", True)
        folder = Path(made["workspace_path"])
        assert folder == home / f"{date.today()} Letter to my landlord{'' if number == 1 else f' {number}'}"
        assert folder.is_dir() and not list(folder.iterdir())
        # Later it can be made freer or stricter, as anywhere.
        changed = client.patch(f"/api/sessions/{made['id']}", json={"agent_mode": "auto"}).json()
        assert changed["agent_mode"] == "auto" and changed["without_project"]
    # Nobody has to choose, and it is nobody's project.
    assert begin(client, "")["workspace_path"] == str(home / str(date.today()))
    assert client.get("/api/projects").json()["projects"] == []
    assert client.get("/api/workspaces/suggested").json()["folders"] == []
    # Everything about branches is for a project.
    for more in ({"own_copy": True}, {"repos": []}, {"issue_number": 1}):
        assert client.post("/api/sessions", json={"workspace_path": no_project.WORK, **more}).status_code == 409


def test_other_sessions_say_nothing_about_it(client: TestClient, tmp_path: Path) -> None:  # noqa: F811
    project = tmp_path / "project"
    project.mkdir()
    made = client.post("/api/sessions", json={"workspace_path": str(project)}).json()
    assert "without_project" not in made
    question = client.post("/api/sessions", json={"workspace_path": no_project.QUESTION, "agent_mode": "auto"}).json()
    # The rule for a question stays, for the quick window and for apps from before.
    assert (question["agent_mode"], question["sandbox_policy"]) == ("ask", "read_only") and "without_project" not in question
    assert [row["path"] for row in client.get("/api/projects").json()["projects"]] == [str(project.resolve())]
    assert client.delete(f"/api/sessions/{question['id']}").json()["deleted"]
    assert not Path(question["workspace_path"]).exists()


def test_alerts_and_widgets_name_only_a_project(client: TestClient, tmp_path: Path) -> None:  # noqa: F811
    assert client.portal is not None
    get = client.app.state.db.get_session  # type: ignore[attr-defined]
    project = tmp_path / "Harbor"
    project.mkdir()
    question = client.post("/api/sessions", json={"workspace_path": no_project.QUESTION}).json()
    harbor = client.post("/api/sessions", json={"workspace_path": str(project)}).json()
    names = [project_name(client.portal.call(get, made["id"])) for made in (begin(client), question, harbor)]
    assert names == ["", "", "Harbor"]


def test_no_key_becomes_a_name(client: TestClient) -> None:  # noqa: F811
    key = "sk-ant-api03-" + "Ab3" * 30
    assert "Ab3Ab3" not in begin(client, f"use {key} for the table")["workspace_path"]


def test_files_stay_when_the_session_goes(client: TestClient) -> None:  # noqa: F811
    empty, full = begin(client, "A question"), begin(client, "A letter")
    letter = Path(full["workspace_path"]) / "Letter.docx"
    letter.write_text("Dear Sam")
    home = letter.parent.parent
    assert client.delete(f"/api/sessions/{empty['id']}").json() == {"deleted": True}
    assert not Path(empty["workspace_path"]).exists()
    said = client.delete(f"/api/sessions/{full['id']}").json()
    assert said["note"] == words.files_stay(no_project.shown(str(letter.parent))) and letter.read_text() == "Dear Sam"
    # Nobody's list any more. What was made there belongs to the person, and so does the place.
    assert client.portal is not None
    db = client.app.state.db  # type: ignore[attr-defined]
    assert client.portal.call(db.own_folders) == set()
    letter.unlink()
    client.portal.call(client.app.state.agent.own_folders.start)  # type: ignore[attr-defined]
    assert letter.parent.is_dir() and home.is_dir()


def test_a_deleted_session_comes_back_to_its_files(client: TestClient) -> None:  # noqa: F811
    made = begin(client)
    folder = Path(made["workspace_path"])
    (folder / "a.txt").write_text("a")
    said = client.delete(f"/api/sessions/{made['id']}", params={"undo": True}).json()
    assert said["note"] == words.files_stay(no_project.shown(str(folder)))
    back = client.post(f"/api/sessions/{made['id']}/undo-delete").json()
    assert back["without_project"] and back["workspace_path"] == str(folder) and (folder / "a.txt").exists()


def test_it_can_become_a_project(client: TestClient) -> None:  # noqa: F811
    made = begin(client, "Garden plan")
    now = client.post(f"/api/sessions/{made['id']}/project")
    assert now.status_code == 200 and "without_project" not in now.json()
    # The same place, so the conversation and its agent go on as before.
    assert now.json()["workspace_path"] == made["workspace_path"]
    assert [row["path"] for row in client.get("/api/projects").json()["projects"]] == [made["workspace_path"]]
    # From now on it is the person's, also while nothing is in it.
    assert client.delete(f"/api/sessions/{made['id']}").json() == {"deleted": True}
    assert Path(made["workspace_path"]).is_dir()
    assert client.post(f"/api/sessions/{made['id']}/project").status_code == 404


def test_another_folder_leaves_nothing_behind(client: TestClient, tmp_path: Path) -> None:  # noqa: F811
    made = begin(client)
    project = tmp_path / "project"
    project.mkdir()
    now = client.patch(f"/api/sessions/{made['id']}", json={"workspace_path": str(project)}).json()
    assert "without_project" not in now and now["workspace_path"] == str(project.resolve())
    assert not Path(made["workspace_path"]).exists() and not Path(made["workspace_path"]).parent.exists()


def test_only_empty_folders_go(tmp_path: Path) -> None:
    for name, inside in (("seen", ".DS_Store"), ("hidden", ".env"), ("plain", "a.txt")):
        folder = tmp_path / name
        folder.mkdir()
        (folder / inside).write_text("")
        assert no_project.leave_nothing(str(folder)) is (name == "seen") and folder.exists() is (name != "seen")
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "link").symlink_to(real)
    assert not no_project.leave_nothing(str(tmp_path / "link")) and real.is_dir()
    assert not no_project.leave_nothing(str(tmp_path / "never there"))


def test_a_repository_further_up_is_not_its_project(client: TestClient, tmp_path: Path) -> None:  # noqa: F811
    """Some people keep the settings of their home folder in Git."""
    git(tmp_path / "home", "init", "-q")
    made = begin(client)
    assert client.get(f"/api/sessions/{made['id']}/git").json()["is_repo"] is False


def test_the_name_may_be_taken_by_a_project(client: TestClient, tmp_path: Path) -> None:  # noqa: F811
    theirs = tmp_path / "home" / "Hypergravity"
    theirs.mkdir()
    git(theirs, "init", "-q")
    assert Path(begin(client)["workspace_path"]).parent == tmp_path / "home" / "Hypergravity Files"
    assert os.listdir(theirs) == [".git"]


async def without_project(desk: Desk, agent: str = "claude", **more: Any) -> SessionSummary:  # noqa: F811
    folder = await desk.runner.own_folders.make("Letter to my landlord")
    desk.folder = Path(folder)
    return await desk.session(agent, **more)


async def is_gone(*folders: Path) -> bool:
    """Windows keeps the folder of a program until it has ended, which is right after the run."""
    end = time.monotonic() + (10 if sys.platform == "win32" else 0)
    while any(folder.exists() for folder in folders) and time.monotonic() < end:
        await asyncio.sleep(0.05)
    return not any(folder.exists() for folder in folders)


async def test_a_question_leaves_nothing_behind(desk: Desk) -> None:  # noqa: F811
    session = await without_project(desk)
    home = desk.folder.parent
    for words_said in ("hello", "and again"):
        assert await desk.says(session, words_said) == "completed"
        # The program couldn't even have started without it.
        assert await is_gone(desk.folder, home)


async def test_what_was_made_stays_and_can_be_made_again(desk: Desk) -> None:  # noqa: F811
    session = await without_project(desk, agent_mode="agent")
    assert await desk.says(session, "hello") == "completed" and await is_gone(desk.folder)
    await desk.runner.handle_user_message(session.id, "write")
    asked = await desk.until(lambda: desk.event("approval_required"), "a question")
    await desk.runner.resolve_approval(asked["approval"]["id"], "approve")
    assert await desk.done(session) == "completed"
    assert (desk.folder / "hello.txt").is_file()


async def test_an_open_terminal_keeps_the_folder(desk: Desk) -> None:  # noqa: F811
    session = await without_project(desk)
    desk.runner.own_folders.is_open = lambda folder: folder == str(desk.folder)
    assert await desk.says(session, "hello") == "completed" and desk.folder.is_dir()


async def test_the_next_start_tidies_what_an_end_left(desk: Desk) -> None:  # noqa: F811
    session = await without_project(desk)
    lost = Path(await desk.runner.own_folders.make("Nobody’s"))
    kept = Path(await desk.runner.own_folders.make("With a file"))
    (kept / "a.txt").write_text("a")
    person = desk.folder.parent / "Mine"
    person.mkdir()
    await desk.runner.own_folders.start()
    assert not desk.folder.exists() and not lost.exists()
    assert (kept / "a.txt").exists() and person.is_dir()
    # The session keeps its place, also against another one with the same words.
    assert await desk.runner.db.own_folders() == {str(desk.folder)}
    assert await desk.runner.own_folders.make("Letter to my landlord") == f"{desk.folder} 2"
    now = await desk.runner.db.get_session(session.id)
    assert now is not None and now.without_project


async def test_agents_know_that_the_folder_is_theirs(desk: Desk) -> None:  # noqa: F811
    session = await without_project(desk)
    await desk.says(session, "hello")
    told = next(args for args in desk.notes("args") if "--append-system-prompt" in args)
    assert told[told.index("--append-system-prompt") + 1] == f"{FOR_AGENTS}\n\n{WITHOUT_PROJECT}"


async def test_a_folder_that_cannot_be_made_is_said(desk: Desk) -> None:  # noqa: F811
    session = await without_project(desk)
    home = desk.folder.parent
    assert await desk.says(session, "hello") == "completed" and await is_gone(home)
    home.write_text("a file where the folders go")
    assert await desk.says(session, "hello") == "error"
    assert (desk.event("error") or {})["message"] == words.NO_OWN_FOLDER
    assert home.read_text() == "a file where the folders go"


async def test_git_looks_no_further_up(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HYPERGRAVITY_DB", str(tmp_path / "x.db"))
    git(tmp_path, "init", "-q")
    inside, beside = tmp_path / "Hypergravity" / "a", tmp_path / "other"
    inside.mkdir(parents=True)
    beside.mkdir()
    assert await git_run.ask(inside, "rev-parse", "--show-toplevel") is None
    assert await git_run.ask(beside, "rev-parse", "--show-toplevel") == str(tmp_path.resolve())
    # A project of its own in there is still one.
    subprocess.run(["git", "init", "-q"], cwd=inside, check=True)
    assert await git_run.ask(inside, "rev-parse", "--show-toplevel") == str(inside.resolve())
