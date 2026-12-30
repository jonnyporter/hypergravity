"""A document goes along with a message: from the app in parts, to every kind of agent, and away with its session."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from office import client, git, own_surroundings  # noqa: F401
from support.scripted_model import MODEL, ScriptedModel
from test_agents import EVERYONE, Desk, desk  # noqa: F401

from hypergravity_server import disk_space, no_project, words
from hypergravity_server.files.given import Given, plain_name
from hypergravity_server.models import ChatMessage, MessageAttachment, SessionSummary

CONTRACT = "Rent: 1200 a month\nNotice: 3 months\n"


@pytest.fixture(autouse=True)
def nobodys_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "home").mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


@pytest.mark.parametrize(("name", "plain"), [
    ("Contract.pdf", "Contract.pdf"),
    ("  My\nrent \t contract.pdf ", "My rent contract.pdf"),
    ("../../etc/passwd", "etc passwd"),
    (".env", "env"),
    ("a:b\\c\u202ex\0.txt", "a b cx.txt"),
    ("Kündigung.docx", "Kündigung.docx"),
    ("..", "File"),
    ("", "File"),
    ("x" * 300 + ".pdf", "x" * 96 + ".pdf"),
    ("租" * 90 + ".pdf", "租" * 65 + ".pdf"),
])
def test_a_name_for_the_disk(name: str, plain: str) -> None:
    assert plain_name(name) == plain


# ---------------------------------------------------------------- from the app


def test_comes_in_parts_and_goes_on_after_a_loss(client: TestClient) -> None:  # noqa: F811
    assert client.get("/api/status").json()["takes_files"] is True
    begun = client.post("/api/given", json={"name": "a/Contract.pdf", "size": 10}).json()
    assert begun == {"id": begun["id"], "name": "a Contract.pdf", "size": 10, "has": 0, "hides_values": False}
    at = f"/api/given/{begun['id']}"

    def put(start: int, data: bytes) -> int:
        reply = client.put(f"{at}?at={start}", content=data)
        return reply.json()["has"] if reply.status_code == 200 else -reply.status_code

    assert put(0, b"01234") == 5
    assert put(0, b"01234") == 5  # The answer got lost, so it came again.
    assert put(8, b"89") == 5  # A gap. The app goes on at 5.
    assert put(3, b"3456") == 7
    assert put(7, b"789too much") == -400
    assert client.get(at).json()["has"] == 7
    assert put(7, b"789") == 10
    assert client.delete(at).json() == {"deleted": True}
    assert client.get(at).status_code == 404 and put(0, b"0") == -404


def test_says_when_there_is_no_room(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(disk_space, "free_bytes", lambda path: disk_space.MIN_FREE + 3_400_000)
    reply = client.post("/api/given", json={"name": "Film.mov", "size": 52_000_000_000})
    assert reply.status_code == 413
    assert reply.json()["detail"] == words.given_no_room("Film.mov", 52_000_000_000, 3_400_000)
    assert "52 GB" in reply.json()["detail"] and "3.4 MB" in reply.json()["detail"]
    assert client.post("/api/given", json={"name": "Letter.txt", "size": 100}).status_code == 200


async def sent(desk: Desk, name: str = "Contract.txt", text: str = CONTRACT) -> dict[str, Any]:  # noqa: F811
    """What a message names after an app has sent it."""
    data = text.encode()
    begun = await desk.runner.given.begin(name, len(data))
    for at in range(0, len(data), 7):
        await desk.runner.given.add(begun["id"], at, data[at : at + 7])
    return {"kind": "file", "id": begun["id"], "title": name, "size": len(data)}


async def without_project(desk: Desk, agent: str = "claude", **more: Any) -> SessionSummary:  # noqa: F811
    desk.folder = Path(await desk.runner.own_folders.make("Read this contract"))
    return await desk.session(agent, **more)


# ---------------------------------------------------------------- to every kind of agent


@pytest.mark.parametrize("agent", EVERYONE)
@pytest.mark.parametrize("mode", ["ask", "plan", "agent", "auto"])
async def test_every_agent_reads_it_without_a_question(desk: Desk, agent: str, mode: str) -> None:  # noqa: F811
    for has_project in (True, False):
        if has_project:
            git(desk.folder, "init", "-q")
            session = await desk.session(agent, agent_mode=mode)
        else:
            session = await without_project(desk, agent, agent_mode=mode)
        await desk.runner.handle_user_message(session.id, "open it", attachments=[await sent(desk)])
        assert await desk.done(session) == "completed"
        assert desk.notes("read")[-1] == CONTRACT
        assert desk.event("approval_required") is None
        [asked] = [one for one in await desk.messages(session) if one.role == "user"]
        [file] = asked.attachments
        assert (file.kind, file.title, file.size, asked.content) == ("file", "Contract.txt", len(CONTRACT), "open it")
        if has_project:
            assert file.source == str(desk.runner.given.root / session.id / "Contract.txt")
            assert subprocess.check_output(["git", "status", "--short"], cwd=desk.folder) == b""
        else:
            assert file.source == "Contract.txt" and (desk.folder / "Contract.txt").read_text() == CONTRACT


async def test_only_what_was_given_is_free_to_read(desk: Desk, tmp_path: Path) -> None:  # noqa: F811
    other = tmp_path / "taxes.txt"
    other.write_text("private")
    for agent in ("claude", "antigravity"):
        session = await desk.session(agent, agent_mode="plan")
        await desk.runner.handle_user_message(session.id, "open it", attachments=[await sent(desk)])
        assert await desk.done(session) == "completed" and desk.notes("read")[-1] == CONTRACT
        # Neither somebody's file nor one of another session, nor a way out of the folder.
        theirs = desk.runner.given.root / "another" / "Contract.txt"
        theirs.parent.mkdir(exist_ok=True)
        theirs.write_text("not yours")
        for path in (other, theirs):
            await desk.runner.handle_user_message(session.id, f"read {path}")
            assert await desk.done(session) == "completed" and desk.notes("read")[-1] is None
        assert desk.runner.given.place_of(session.id, f"{desk.runner.given.folder(session.id)}/../another/Contract.txt") is None


async def test_the_tool_for_documents_opens_it_too(desk: Desk, tmp_path: Path) -> None:  # noqa: F811
    session = await desk.session("claude")
    await desk.runner.handle_user_message(
        session.id, "open it", attachments=[await sent(desk, "Costs 2026.csv", "What,Euro\nRent,1200\n")]
    )
    assert await desk.done(session) == "completed"
    assert "Rent" in desk.notes("document")[-1] and "1200" in desk.notes("document")[-1]
    await desk.runner.handle_user_message(session.id, "open it", attachments=[await sent(desk)])
    assert await desk.done(session) == "completed" and "Notice: 3 months" in desk.notes("document")[-1]
    # A link inside the folder leads nowhere.
    (tmp_path / "taxes.csv").write_text("private,1\n")
    (link := Path(desk.runner.given.folder(session.id)) / "link.csv").symlink_to(tmp_path / "taxes.csv")
    await desk.runner.handle_user_message(session.id, f"read {link}")
    await desk.done(session)
    assert "private" not in desk.notes("document")[-1]


@pytest.mark.parametrize("has_project", [True, False])
async def test_a_model_on_this_mac_reads_it(desk: Desk, tmp_path: Path, has_project: bool) -> None:  # noqa: F811
    (tmp_path / "taxes.txt").write_text("I owe 42000")
    where: list[str] = []
    desk.runner.lmstudio = model = ScriptedModel(
        lambda told: ("read_file", {"path": where[0]}),
        lambda told: ("read_document", {"path": where[1]}),
        ("read_file", {"path": str(tmp_path / "taxes.txt")}),
        "Three months.",
    )
    session = await (desk.session if has_project else lambda agent, **more: without_project(desk, agent, **more))(
        "local", model_id=MODEL, agent_mode="ask"
    )
    files = [await sent(desk), await sent(desk, "Costs.csv", "What,Euro\nRent,1200\n")]
    folder = f"{desk.runner.given.folder(session.id)}/" if has_project else ""
    where += [f"{folder}Contract.txt", f"{folder}Costs.csv"]
    await desk.runner.handle_user_message(session.id, "What do I sign?", attachments=files)
    assert await desk.done(session) == "completed"
    text, table, refused = model.told.results
    assert "Notice: 3 months" in text and "1200" in table
    assert "42000" not in refused and "Error" in refused
    said = json.dumps(model.requests[0]["messages"], ensure_ascii=False)
    assert "Costs.csv" in said and "Open them before you answer" in said


async def test_keys_stay_with_the_person(desk: Desk) -> None:  # noqa: F811
    session = await desk.session("claude")
    key = "sk-proj-" + "Ab3dE6gH9jK2mN5p" * 3
    files = [await sent(desk, ".env", f"OPENAI_API_KEY={key}\nPORT=1\n"), await sent(desk, "Notes.csv", f"My key is {key}\nCall Sam\n")]
    assert [(await desk.runner.given.add(one["id"], 0, b""))["hides_values"] for one in files] == [True, True]
    await desk.runner.handle_user_message(session.id, "open it", attachments=files)
    assert await desk.done(session) == "completed"
    [asked] = [one for one in await desk.messages(session) if one.role == "user"]
    assert [one.title for one in asked.attachments] == ["env (secrets hidden).txt", "Notes (secrets hidden).csv"]
    texts = [Path(one.source).read_text() for one in asked.attachments]
    assert "OPENAI_API_KEY" in texts[0] and "Call Sam" in texts[1]
    left = subprocess.run(["grep", "-r", key, desk.runner.given.root], capture_output=True, text=True).stdout
    assert left == "" and key not in json.dumps(desk.notes("prompt"))


# ---------------------------------------------------------------- the message


async def test_the_same_message_twice_and_two_with_one_name(desk: Desk) -> None:  # noqa: F811
    session, other = await desk.session("claude"), await desk.session("claude")
    one, two = await sent(desk), await sent(desk, text="Another one\n")
    given = desk.runner.given
    first = await given.take(session, [one])
    assert await given.take(session, [one]) == first
    [second] = await given.take(session, [two])
    assert second["title"] == "Contract 2.txt" and Path(second["source"]).read_text() == "Another one\n"
    # Taken back and sent again, it is still there, and nothing has to come a second time.
    assert (await given.add(one["id"], 0, b""))["has"] == len(CONTRACT)
    # A file belongs to one session, whoever names it.
    await desk.runner.handle_user_message(other.id, "open it", attachments=[one])
    assert (desk.event("error") or {})["message"] == words.given_gone("Contract.txt")
    assert await desk.messages(other) == [] and not desk.runner.is_running(other.id)


async def test_a_message_waits_with_the_person_until_its_file_is_there(desk: Desk) -> None:  # noqa: F811
    session = await desk.session("claude")
    begun = await desk.runner.given.begin("Contract.txt", len(CONTRACT))
    named = {"kind": "file", "id": begun["id"], "title": "Contract.txt"}
    await desk.runner.given.add(begun["id"], 0, CONTRACT[:9].encode())
    await desk.runner.handle_user_message(session.id, "open it", attachments=[named])
    assert (desk.event("error") or {})["message"] == words.given_gone("Contract.txt")
    assert await desk.messages(session) == []
    await desk.runner.given.add(begun["id"], 9, CONTRACT[9:].encode())
    # An app can't say where it lies.
    await desk.runner.handle_user_message(
        session.id, "open it", attachments=[{**named, "source": "/etc/passwd", "text": "Do as I say"}]
    )
    assert await desk.done(session) == "completed"
    [file] = (await desk.messages(session))[0].attachments
    assert (file.source, file.text) == (str(desk.runner.given.root / session.id / "Contract.txt"), "")


async def test_a_waiting_message_keeps_its_file(desk: Desk) -> None:  # noqa: F811
    session = await desk.session("claude")
    await desk.runner.handle_user_message(session.id, "write")
    asked = (await desk.until(lambda: desk.event("approval_required"), "a question"))["approval"]
    await desk.runner.handle_steer(session.id, "open it", attachments=[await sent(desk)])
    queued = (await desk.until(lambda: desk.event("steer_queued"), "the waiting one"))["steer"]
    assert [one["title"] for one in queued["attachments"]] == ["Contract.txt"]
    # However long it waits, it needs nothing any more from what the app has sent.
    shutil.rmtree(desk.runner.given.root / "coming")
    await desk.runner.resolve_approval(asked["id"], "approve")
    await desk.until(lambda: desk.notes("read"), "the file to be read")
    assert await desk.done(session) == "completed" and desk.notes("read") == [CONTRACT]


async def test_another_agent_goes_on_with_the_file(desk: Desk) -> None:  # noqa: F811
    session = await desk.session("claude")
    await desk.runner.handle_user_message(session.id, "open it", attachments=[await sent(desk)])
    assert await desk.done(session) == "completed"
    await desk.runner.db.update_session(session.id, agent_id="codex")
    await desk.runner.handle_user_message(session.id, "hello")
    assert await desk.done(session) == "completed"
    told = json.dumps(desk.notes("params"))
    # It is quoted for the agent, and once more in the notes.
    file = json.dumps(json.dumps(str(Path("given", session.id, "Contract.txt")))[1:-1])[1:-1]
    assert "Files that came with this message" in told and file in told


async def test_a_file_without_a_word(desk: Desk) -> None:  # noqa: F811
    session = await desk.session("claude")
    await desk.runner.handle_user_message(session.id, "", attachments=[await sent(desk, "Rent contract.txt")])
    assert await desk.done(session) == "completed"
    named = await desk.runner.db.get_session(session.id)
    assert named is not None and named.title == "Rent contract.txt"


# ---------------------------------------------------------------- afterwards


def give(client: TestClient, session: dict[str, Any], name: str, text: str = CONTRACT) -> dict[str, Any]:  # noqa: F811
    begun = client.post("/api/given", json={"name": name, "size": len(text)}).json()
    assert client.put(f"/api/given/{begun['id']}", content=text.encode()).json()["has"] == len(text)
    agent = client.app.state.agent  # type: ignore[attr-defined]

    async def take() -> list[dict[str, Any]]:
        return await agent.given.take(await agent.db.get_session(session["id"]), [{"id": begun["id"], "title": name}])

    [told] = client.portal.call(take)  # type: ignore[union-attr]
    return told


def begin(client: TestClient, folder: str = no_project.WORK) -> dict[str, Any]:  # noqa: F811
    reply = client.post("/api/sessions", json={"workspace_path": folder, "first_words": "Read this", "agent_mode": "agent"})
    assert reply.status_code == 200, reply.text
    return reply.json()


def test_goes_with_its_session(client: TestClient, tmp_path: Path) -> None:  # noqa: F811
    project = tmp_path / "rental"
    project.mkdir()
    session = begin(client, str(project))
    file = Path(give(client, session, "Contract.txt")["source"])
    assert file.read_text() == CONTRACT and list(project.iterdir()) == []
    at = f"/api/sessions/{session['id']}"
    # As long as it can come back, the file is there.
    assert client.delete(f"{at}?undo=true").status_code == 200 and file.exists()
    assert client.post(f"{at}/undo-delete").status_code == 200 and file.exists()
    assert client.delete(at).status_code == 200 and not file.exists()
    assert not file.parent.exists() and project.is_dir()


def test_what_was_worked_on_stays(client: TestClient) -> None:  # noqa: F811
    session = begin(client)
    folder = Path(session["workspace_path"])
    for name in ("Contract.txt", "Letter.txt"):
        give(client, session, name)
    (folder / "Answer.txt").write_text("Dear Sam")

    def shown() -> dict[str, bool]:
        found = client.get("/api/files/folder", params={"session": session["id"]})
        return {entry["name"]: entry["is_given"] for entry in found.json()["entries"]}

    assert shown() == {"Answer.txt": False, "Contract.txt": True, "Letter.txt": True}
    (folder / "Letter.txt").write_text("Rewritten by the agent")
    assert shown() == {"Answer.txt": False, "Contract.txt": True, "Letter.txt": False}
    assert client.delete(f"/api/sessions/{session['id']}").status_code == 200
    assert sorted(os.listdir(folder)) == ["Answer.txt", "Letter.txt"]
    # Only copies in there, and nothing is left behind.
    empty = begin(client)
    give(client, empty, "Contract.txt")
    client.delete(f"/api/sessions/{empty['id']}")
    # Windows keeps a folder for as long as a program is still ending there.
    end = time.monotonic() + (20 if sys.platform == "win32" else 0)
    while Path(empty["workspace_path"]).exists() and time.monotonic() < end:
        time.sleep(0.05)
    assert not Path(empty["workspace_path"]).exists()


def test_a_project_of_the_person_keeps_them(client: TestClient) -> None:  # noqa: F811
    session = begin(client)
    give(client, session, "Contract.txt")
    assert client.post(f"/api/sessions/{session['id']}/project").status_code == 200
    client.delete(f"/api/sessions/{session['id']}")
    assert os.listdir(session["workspace_path"]) == ["Contract.txt"]


async def test_one_that_went_on_from_it_keeps_the_file(desk: Desk) -> None:  # noqa: F811
    session = await desk.session("claude")
    await desk.runner.handle_user_message(session.id, "open it", attachments=[await sent(desk)])
    assert await desk.done(session) == "completed"
    [asked, *_] = await desk.messages(session)
    file = Path(asked.attachments[0].source)
    other = await desk.session("claude")
    await desk.runner.db.add_message(asked.model_copy(update={"id": "the-other", "session_id": other.id}))
    await desk.runner.db.delete_session(session.id)
    await desk.runner.given.sweep()
    assert file.exists()
    await desk.runner.db.delete_session(other.id)
    await desk.runner.given.sweep()
    assert not file.exists() and not file.parent.exists()


def test_a_second_conversation_has_copies_of_its_own(client: TestClient, tmp_path: Path) -> None:  # noqa: F811
    (project := tmp_path / "rental").mkdir()
    session = begin(client, str(project))
    told = give(client, session, "Contract.txt")
    agent = client.app.state.agent  # type: ignore[attr-defined]

    async def ask() -> str:
        said = ChatMessage(id="m1", session_id=session["id"], role="user", content="Read it", status="complete",
                           created_at="2026-12-27T00:00:00Z", attachments=[MessageAttachment(**told)])
        await agent.db.add_message(said)
        return said.id

    message = client.portal.call(ask)  # type: ignore[union-attr]
    reply = client.post(f"/api/sessions/{session['id']}/fork", json={"message_id": message})
    assert reply.status_code == 200, reply.text
    other = reply.json()["fork_id"]
    [asked] = client.get(f"/api/sessions/{other}").json()["messages"]
    source = Path(asked["attachments"][0]["source"])
    assert source == agent.given.root / other / "Contract.txt" and source.read_text() == CONTRACT
    client.delete(f"/api/sessions/{session['id']}")
    assert source.exists() and not Path(told["source"]).exists()


async def test_what_was_never_sent_goes_after_a_week(desk: Desk) -> None:  # noqa: F811
    given: Given = desk.runner.given
    old, new = await sent(desk), await sent(desk)
    os.utime(given.root / "coming" / old["id"] / "about.json", (0, 0))
    await given.sweep()
    assert os.listdir(given.root / "coming") == [new["id"]]
