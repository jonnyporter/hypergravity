"""Recovery uses the same delivery ID even when the reply went missing."""

from __future__ import annotations

import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from office import client, own_surroundings
from test_branches import history, rewind, say
from test_hyg import Home
from test_sure import session

from hypergravity_server.db import utc_now
from hypergravity_server.delivery import Delivery
from hypergravity_server.models import ChatMessage


def prepare(client: TestClient, path: str, words: str, **more: Any) -> dict[str, Any]:
    detail = client.get(path).json()
    point = detail["messages"][-1]["id"] if detail["messages"] else None
    return dict(detail["delivery"], id=str(uuid.uuid4()), written_at=time.time(), last_id=point, content=words) | more


def send(client: TestClient, path: str, body: dict[str, Any]) -> dict[str, str]:
    reply = client.post(path + "/outbox", json=body)
    assert reply.status_code == 200, reply.text
    assert reply.headers["cache-control"] == "no-store"
    return reply.json()


@pytest.fixture
def ready(client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    agent = client.app.state.agent

    async def answer(sid: str, run: str) -> None:
        await agent.finish_run(sid, run, "completed", None)

    monkeypatch.setattr(agent, "_run_loop", answer)
    return session(client, tmp_path)


def test_a_lost_reply_across_rewind_and_removal(client: TestClient, ready: str) -> None:
    assert client.portal
    body = prepare(client, ready, "only once")
    probe = dict(body, content=None)
    assert send(client, ready, probe)["state"] == "ready"
    assert not history(client, ready)
    with ThreadPoolExecutor(2) as pool:
        one, two = list(pool.map(lambda _: send(client, ready, body), range(2)))
    assert one == two and one["state"] == "sent"
    assert history(client, ready) == ["only once"]
    assert client.get(ready).json()["messages"][0]["id"] == one["message_id"]
    rewind(client, ready, one["message_id"])
    assert send(client, ready, body) == one
    assert history(client, ready) == []
    sid = ready.split("/")[-1]
    client.portal.call(client.app.state.db.soft_delete_session, sid, utc_now())
    assert send(client, ready, probe) == one
    assert client.portal.call(client.app.state.db.delete_session, sid)
    assert send(client, ready, body) == one


def test_order_and_an_intervening_turn(client: TestClient, ready: str) -> None:
    first = prepare(client, ready, "first")
    second = prepare(client, ready, "second", after_id=first["id"])
    third = prepare(client, ready, "third", after_id=second["id"])
    assert send(client, ready, second)["state"] == "changed"
    assert send(client, ready, first)["state"] == "sent"
    say(client, ready, "reply", "assistant")
    assert send(client, ready, second)["state"] == "sent"
    say(client, ready, "another request")
    assert send(client, ready, third)["state"] == "changed"
    assert history(client, ready) == ["first", "reply", "second", "another request"]
    reviewed = prepare(client, ready, "third", id=third["id"])
    assert send(client, ready, reviewed)["state"] == "sent"
    assert history(client, ready)[-1] == "third"


def test_old_missing_wrong_mac_and_a_rewind_to_the_same_point(client: TestClient, ready: str) -> None:
    assert client.portal
    body = prepare(client, ready, "later")
    assert send(client, ready, dict(body, server_id="another"))["state"] == "wrong"
    assert send(client, ready, dict(body, written_at=time.time() - 3601))["state"] == "old"
    say(client, ready, "one")
    assert send(client, ready, body)["state"] == "changed"
    rewind(client, ready, "one")
    assert not history(client, ready)
    assert send(client, ready, body)["state"] == "changed"
    sid = ready.split("/")[-1]
    client.portal.call(client.app.state.db.soft_delete_session, sid, utc_now())
    assert send(client, ready, body)["state"] == "gone"
    assert client.portal.call(client.app.state.db.list_messages, sid) == []
    client.portal.call(client.app.state.db.restore_session, sid)
    assert send(client, ready, body)["state"] == "changed"


def test_busy_private_and_no_half_receipt(client: TestClient, ready: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert client.portal
    sid = ready.split("/")[-1]
    body = prepare(client, ready, "something")
    rt = client.app.state.agent._rt(sid)
    rt.active_run_id = "other"
    try:
        assert send(client, ready, body)["state"] == "busy"
    finally:
        rt.active_run_id = None
    value = "never-stored-value-234567890"
    (tmp_path / ".env").write_text("SERVICE_KEY=" + value)
    assert send(client, ready, dict(body, content=value))["state"] == "blocked"
    assert not history(client, ready)
    db = client.app.state.db
    original = Delivery.record

    async def broken(self, conn, sid, mid):
        assert await original(self, conn, sid, mid)
        raise RuntimeError("interrupted")

    async def attempt() -> None:
        msg = ChatMessage(id="once", session_id=sid, role="user", content="something", created_at=utc_now())
        await db.add_message(msg, delivery=Delivery(**body))

    with monkeypatch.context() as patch:
        patch.setattr(Delivery, "record", broken)
        with pytest.raises(RuntimeError, match="interrupted"):
            client.portal.call(attempt)
    assert not history(client, ready)
    assert send(client, ready, body)["state"] == "sent"
    assert history(client, ready) == ["something"]


def test_restarting_the_helper_after_acceptance(tmp_path: Path) -> None:
    first = Home(tmp_path)
    try:
        folder = first.folder("offline")
        sid = first.api("POST", "/api/sessions", json={"workspace_path": str(folder)})["id"]
        path = f"/api/sessions/{sid}"
        body = dict(first.api("GET", path)["delivery"], id=str(uuid.uuid4()), written_at=time.time(),
                    last_id=None, content="once")
        result = first.api("POST", path + "/outbox", json=body)
        assert result["state"] == "sent"
    finally:
        first.close()
    second = Home(tmp_path)
    try:
        assert second.api("POST", path + "/outbox", json=body) == result
        assert [m["content"] for m in second.api("GET", path)["messages"] if m["role"] == "user"] == ["once"]
    finally:
        second.close()


def test_one_worker_picture_receipt_fork_and_rewind(client: TestClient, ready: str, monkeypatch) -> None:
    from hypergravity_server.models import TurnWorker

    worker = TurnWorker(agent_id="codex", model_id="one", name="Codex", model_name="One")
    picture = "data:image/png;base64,iVBORw0KGgo="
    available: list[TurnWorker] = []

    async def choices(*args):
        return available

    monkeypatch.setattr(client.app.state.agent, "turn_workers", choices)
    body = prepare(client, ready, "review")
    body["worker_message"] = {"worker": worker.model_dump(), "content": body.pop("content"), "images": [picture]}
    from hypergravity_server import words

    assert send(client, ready, body) == {"state": "blocked", "blocked": words.NOT_OFFERED}
    available.append(worker.model_copy(update={"blocked": "Sign in."}))
    assert send(client, ready, body) == {"state": "blocked", "blocked": "Sign in."}
    assert history(client, ready) == []
    available[0] = worker
    sent = send(client, ready, body)
    assert sent["state"] == "sent" and send(client, ready, body) == sent
    fork = client.post(ready + "/fork", json={"message_id": sent["message_id"]})
    assert fork.status_code == 200
    older = rewind(client, ready, sent["message_id"])
    for sid in (older["fork_id"], fork.json()["fork_id"]):
        detail = client.get("/api/sessions/" + sid).json()
        assert detail["session"]["agent_id"] != "codex"
        [message] = detail["messages"]
        assert (message["content"], message["image_data_urls"]) == ("review", [picture])
        assert message["worker"] == worker.model_dump()
    assert send(client, ready, body) == sent
    assert history(client, ready) == []


def test_files_come_with_a_message_that_waited(client: TestClient, ready: str) -> None:
    begun = client.post("/api/given", json={"name": "Contract.txt", "size": 9}).json()
    body = prepare(client, ready, "What do I sign?")
    body["file_message"] = {"content": body.pop("content"), "files": [{"id": begun["id"], "title": "Contract.txt"}]}
    # An older helper reads this as a question about where it stands, and so does this one before the files are there.
    assert send(client, ready, {k: v for k, v in body.items() if k != "file_message"})["state"] == "ready"
    assert send(client, ready, body)["state"] == "blocked" and history(client, ready) == []
    client.put(f"/api/given/{begun['id']}", content=b"3 months\n")
    sent = send(client, ready, body)
    assert sent["state"] == "sent" and send(client, ready, body) == sent
    [message] = client.get(ready).json()["messages"]
    assert message["content"] == "What do I sign?"
    assert [(file["title"], file["size"]) for file in message["attachments"]] == [("Contract.txt", 9)]
    assert Path(message["attachments"][0]["source"]).read_text() == "3 months\n"


def test_picture_and_caption_share_one_receipt(client: TestClient, ready: str) -> None:
    picture = "data:image/png;base64,iVBORw0KGgo="
    body = prepare(client, ready, "check")
    body["picture_message"] = {"caption": body.pop("content"), "images": [picture]}
    assert send(client, ready, {k: v for k, v in body.items() if k != "picture_message"})["state"] == "ready"
    sent = send(client, ready, body)
    assert sent["state"] == "sent" and send(client, ready, body) == sent
    messages = client.get(ready).json()["messages"]
    assert [(m["content"], m["image_data_urls"]) for m in messages] == [("check", [picture])]
