"""A rewind keeps the old thread, including when the next attempt goes back further."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from office import client, git, make_repo, own_surroundings
from test_sure import see, session, yes

from hypergravity_server import branch_store, git_work
from hypergravity_server.db import utc_now
from hypergravity_server.models import Asked, ChatMessage, QueuedSteer, UserQuestion


def say(client: TestClient, path: str, content: str, role: str = "user", **fields) -> ChatMessage:
    assert client.portal
    message = ChatMessage(id=content, session_id=path.split("/")[-1], role=role, content=content,
                          created_at=utc_now(), **fields)
    return client.portal.call(client.app.state.db.add_message, message)


def history(client: TestClient, path: str) -> list[str]:
    return [m["content"] for m in client.get(path).json()["messages"]]


def rewind(client: TestClient, path: str, message: str, **options):
    body = {"message_id": message, "last_id": client.get(path).json()["messages"][-1]["id"], **options}
    url = path + "/rewind"
    result = client.post(url, json=body, headers=yes(see(client, "POST", url, body)))
    assert result.status_code == 200, result.text
    return result.json()


def test_fork_after_any_message_and_rewind_twice(client: TestClient, tmp_path: Path) -> None:
    assert client.portal
    db = client.app.state.db
    path = session(client, tmp_path)
    sid = path.split("/")[-1]
    say(client, path, "request")
    say(client, path, "first", "assistant")
    say(client, path, "fresh", asked=Asked(do="hand_over", clean=True))
    say(client, path, "later", "assistant")
    workers = ("claude", "codex", "antigravity", "acp:other")
    for worker in workers:
        client.portal.call(db.set_agent_ref, sid, worker, "private", "later")
    branch = client.post(path + "/fork", json={"message_id": "first"})
    assert branch.status_code == 200, branch.text
    fork = "/api/sessions/" + branch.json()["fork_id"]
    assert history(client, fork) == ["request", "first"]
    assert history(client, path) == ["request", "first", "fresh", "later"]
    for worker in workers:
        assert client.portal.call(db.get_agent_ref, branch.json()["fork_id"], worker) == (None, None)
        assert client.portal.call(db.get_agent_ref, sid, worker) == ("private", "later")
    old = "/api/sessions/" + rewind(client, path, "fresh")["fork_id"]
    assert history(client, path) == ["request", "first"]
    assert history(client, old) == ["request", "first", "fresh", "later"]
    for worker in workers:
        assert client.portal.call(db.get_agent_ref, sid, worker) == (None, None)
        assert client.portal.call(db.get_agent_ref, old.split("/")[-1], worker) == (None, None)
    assert client.get(old).json()["messages"][2]["asked"]["clean"]
    assert {f["message_id"] for f in client.get(path).json()["forks"]} == {"first"}
    older = "/api/sessions/" + rewind(client, path, "request")["fork_id"]
    assert history(client, path) == [] and history(client, older) == ["request", "first"]
    assert client.get(path).json()["forks"][0]["message_id"] is None
    assert {"/api/sessions/" + f["session_id"] for f in client.get(older).json()["forks"]} == {fork, old, path}
    assert client.post(path + "/fork", json={"message_id": "later"}).status_code == 404


def test_interruption_rolls_back_messages_search_and_link(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = session(client, tmp_path)
    say(client, path, "first")
    say(client, path, "next")
    body = {"message_id": "next", "last_id": "next"}
    url = path + "/rewind"
    view = see(client, "POST", url, body)

    async def interrupt(*args, **kwargs) -> None:
        raise branch_store.Changed()

    monkeypatch.setattr(client.app.state.db, "_sync_session_search_row", interrupt)
    assert client.post(url, json=body, headers=yes(view)).status_code == 409
    assert history(client, path) == ["first", "next"]
    assert not client.get(path).json()["forks"]
    assert client.portal

    async def indexed() -> list[str]:
        async with client.app.state.db._connect() as conn:
            rows = await conn.execute_fetchall("SELECT session_id FROM search_index WHERE kind = 'message'")
            return [sid for sid, in rows]

    assert client.portal.call(indexed) == [path.split("/")[-1]] * 2


def test_rewind_requires_a_decision_and_the_tail_it_named(client: TestClient, tmp_path: Path) -> None:
    path = session(client, tmp_path)
    say(client, path, "one")
    body = {"message_id": "one", "last_id": "one"}
    url = path + "/rewind"
    assert client.post(url, json=body).status_code == 409
    view = see(client, "POST", url, body)
    say(client, path, "two")
    assert client.post(url, json=body, headers=yes(view)).status_code == 409
    assert history(client, path) == ["one", "two"]


def test_copied_quotes_still_lead_to_their_answers(client: TestClient, tmp_path: Path) -> None:
    path = session(client, tmp_path)
    say(client, path, "opening")
    say(client, path, "answer", "assistant")
    text = "> [message answer]\n> answer\nWhy?"
    say(client, path, text)
    saved = "/api/sessions/" + rewind(client, path, text)["fork_id"]
    original = client.get(path).json()
    assert original["history_revision"] == 1
    assert original["forks"][0]["target_id"] == text
    for _ in range(2):
        detail = client.get(saved).json()
        first, answer, quoted = detail["messages"]
        assert detail["quote_ids"]["answer"] == answer["id"]
        assert quoted["content"] == text
        result = client.post(saved + "/fork", json={"message_id": quoted["id"]})
        saved = "/api/sessions/" + result.json()["fork_id"]


def test_no_more_rights_and_no_new_grants(client: TestClient, tmp_path: Path) -> None:
    assert client.portal
    db = client.app.state.db
    for policy, expected in (("read_only", "read_only"), ("unrestricted", "workspace")):
        async def make():
            return await db.create_session(
                title="Branch", workspace_path=str(tmp_path), model_id="local", sandbox_policy=policy,
                agent_mode="auto", auto_approve=True,
            )

        path = "/api/sessions/" + client.portal.call(make).id
        say(client, path, policy)
        fork = client.post(path + "/fork", json={"message_id": policy}).json()["fork_id"]
        child = client.portal.call(db.get_session, fork)
        assert child.sandbox_policy == expected
        assert child.agent_mode == "auto" and not child.bypass and not child.auto_approve


@pytest.mark.parametrize("busy", ["running", "queued", "question", "landing", "disk"])
def test_rewind_leaves_unfinished_work_alone(client: TestClient, tmp_path: Path, busy: str) -> None:
    assert client.portal
    path = session(client, tmp_path)
    msg = say(client, path, "one")
    sid = msg.session_id
    state = client.app.state
    rt = state.agent._rt(sid)
    body = {"message_id": "one", "last_id": "one"}
    url = path + "/rewind"
    view = see(client, "POST", url, body)
    if busy == "running":
        rt.active_run_id = "working"
    elif busy == "queued":
        rt.steer_queue.append(QueuedSteer(id="q", content="next", created_at=utc_now()))
    elif busy == "question":
        client.portal.call(state.db.create_question, UserQuestion(
            id="q", session_id=sid, tool_call_id="t", question="Which?", created_at=utc_now()))
    elif busy == "landing":
        state.work.records[sid].landing_pending = True
    else:
        state.db.disk_paused.add(sid)
    try:
        assert client.post(url, json=body, headers=yes(view)).status_code == 409
        assert history(client, path) == ["one"]
        assert not client.get(path).json()["forks"]
    finally:
        rt.active_run_id = None
        rt.steer_queue.clear()
        state.db.disk_paused.discard(sid)
        state.work.records[sid].landing_pending = False


def test_files_keep_later_edits_and_undo_only_our_change(client: TestClient, tmp_path: Path) -> None:
    assert client.portal
    root = make_repo(tmp_path / "work")
    path = session(client, root)
    sid = say(client, path, "change").session_id
    state = client.app.state
    source = client.portal.call(state.db.get_session, sid)
    files = ["ours", "theirs", "more"]
    for name in files:
        (root / name).write_text("before")
    client.portal.call(git_work.take_snapshot, str(root), sid, "change")
    for name in files[:2]:
        (root / name).write_text("after")
        client.portal.call(state.work.wrote, source, name, name, b"before", b"after")
    (root / "more").write_text("another session")
    say(client, path, "ready", "assistant")
    body = {"message_id": "change", "last_id": "ready", "files": True}
    url = path + "/rewind"
    initial = see(client, "POST", url, body)
    (root / "theirs").write_text("manual")
    denied = client.post(url, json=body, headers=yes(initial))
    assert denied.status_code == 409 and (root / "ours").read_text() == "after"
    view = see(client, "POST", url, body)
    assert all(any(name in line for line in view["facts"]) for name in files)
    result = client.post(url, json=body, headers=yes(view))
    assert result.status_code == 200, result.text
    assert sorted(result.json()["kept"]) == ["more", "theirs"]
    assert (root / "ours").read_text() == "before" and history(client, path) == []
    client.portal.call(git_work.go_back, str(root), sid, "undo")
    assert [(root / f).read_text() for f in files] == ["after", "manual", "another session"]


def test_going_back_across_a_merge_and_restore(client: TestClient, tmp_path: Path) -> None:
    assert client.portal
    root = make_repo(tmp_path / "work")
    path = session(client, root)
    state = client.app.state
    sid = say(client, path, "start").session_id
    source = client.portal.call(state.db.get_session, sid)
    client.portal.call(git_work.take_snapshot, str(root), sid, "start")
    git(root, "switch", "-c", "other")
    (root / "b.txt").write_text("merged")
    client.portal.call(state.work.wrote, source, "b", "b.txt", b"b\n", b"merged")
    git(root, "commit", "-am", "Second")
    git(root, "switch", "main")
    git(root, "merge", "--no-ff", "-m", "Bring in second", "other")
    tip = git(root, "rev-parse", "HEAD")
    say(client, path, "again")
    client.portal.call(git_work.take_snapshot, str(root), sid, "again")
    a = root / "a.txt"
    before = a.read_bytes()
    a.write_text("discarded")
    client.portal.call(state.work.wrote, source, "a", "a.txt", before, b"discarded")
    client.portal.call(git_work.go_back, str(root), sid, "again")
    assert a.read_bytes() == before
    a.write_text("by hand")
    a.write_text("last")
    client.portal.call(state.work.wrote, source, "more", "a.txt", b"by hand", b"last")
    result = rewind(client, path, "start", files=True)
    assert sorted(result["kept"]) == ["a.txt", "b.txt"]
    assert a.read_text() == "last" and (root / "b.txt").read_text() == "merged"
    assert git(root, "rev-parse", "HEAD") == tip
    assert history(client, "/api/sessions/" + result["fork_id"]) == ["start", "again"]
    client.portal.call(git_work.go_back, str(root), sid, "undo")
    assert a.read_text() == "last"


@pytest.mark.parametrize("sums_up", [False, True])
def test_a_fork_reuses_the_shared_tokens(client: TestClient, tmp_path: Path, sums_up: bool) -> None:
    from test_mlx_worker import Bench

    from hypergravity_server.agent import MODE_INSTRUCTIONS
    from hypergravity_server.conversation import write_out

    assert client.portal
    path = session(client, tmp_path)
    sid = say(client, path, "question").session_id
    say(client, path, "answer", "assistant")
    say(client, path, "original")
    made = client.post(path + "/fork", json={"message_id": "answer"}).json()
    fork = made["fork_id"]
    say(client, "/api/sessions/" + fork, "alternative")
    bench = Bench(lambda _: "done<|im_end|>", sums_up=sums_up)
    db = client.app.state.db

    def read(key: str):
        history = client.portal.call(db.list_messages, key)
        messages = write_out(client.portal.call(db.get_session, key), history, modes=MODE_INSTRUCTIONS, room=4096)
        return bench.answer(messages, conversation=key)[-1]

    first = read(sid)
    previous = bench.worker._kept.talks[sid].tokens[:]
    other = read(fork)
    start = bench.words.text(previous).rindex("original")
    common = bench.count(bench.words.text(previous)[:start])
    assert other["kept"] + other["read"] == first["read"]
    assert other["kept"] == common
    assert previous == bench.worker._kept.talks[sid].tokens


def test_rewind_beyond_the_model_window_preserves_the_import_summary(client: TestClient, tmp_path: Path) -> None:
    from hypergravity_server.agent import MODE_INSTRUCTIONS
    from hypergravity_server.conversation import write_out

    assert client.portal
    db = client.app.state.db

    async def make():
        return await db.create_session(
            title="Imported", workspace_path=str(tmp_path), model_id="local", imported_summary="From earlier",
        )

    source = client.portal.call(make)
    path = "/api/sessions/" + source.id
    say(client, path, "opening")
    say(client, path, "omitted", "assistant")
    say(client, path, "another")
    large = "more words " * 3000
    client.portal.call(db.add_message, ChatMessage(
        id="large", session_id=source.id, role="assistant", content=large, created_at=utc_now()))
    say(client, path, "recent")
    messages = client.portal.call(db.list_messages, source.id)
    window = write_out(source, messages, modes=MODE_INSTRUCTIONS, room=1024)
    assert "omitted" not in str(window)
    saved = rewind(client, path, "another")["fork_id"]
    assert history(client, path) == ["opening", "omitted"]
    assert history(client, "/api/sessions/" + saved) == [m.content for m in messages]
    for key in (source.id, saved):
        assert client.portal.call(db.get_imported_context, key)[1] == "From earlier"
