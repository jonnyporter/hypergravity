"""The short view is only for the model. The person always has all their messages."""

from pathlib import Path

from fastapi.testclient import TestClient
from office import client
from test_branches import say
from test_sure import session

from hypergravity_server import conversation
from hypergravity_server.agent import MODE_INSTRUCTIONS
from hypergravity_server.models import Asked


def test_compact_and_restore_the_prompt_only(client: TestClient, tmp_path: Path, monkeypatch) -> None:
    assert client.portal
    path = session(client, tmp_path)
    state = client.app.state
    model = state.agent.lmstudio
    url = path + "/context"
    assert client.get(url).json() == {"supported": False}
    monkeypatch.setattr(model, "is_ours", lambda key: True)
    say(client, path, "Build a blue clock.")
    say(client, path, "Chose a round dial. " + "detail " * 600, "assistant", reasoning_content="private reasoning")
    say(client, path, "Keep seconds visible.")
    say(client, path, "Done.", "assistant")
    original = client.get(path).json()["messages"]
    sid = path.split("/")[-1]

    def prompt():
        current = client.portal.call(state.db.get_session, sid)
        history = client.portal.call(state.db.list_messages, sid)
        return str(conversation.write_out(current, history, modes=MODE_INSTRUCTIONS, room=32768))

    before = prompt()
    info = client.get(url).json()
    assert info["can_compact"] and info["estimated"] and not info["compacted"]
    compact = {"action": "compact", "revision": info["revision"]}
    with monkeypatch.context() as p:
        p.setattr(state.agent, "is_running", lambda key: True)
        assert client.post(url, json=compact).status_code == 409
    response = client.post(url, json=compact)
    assert response.status_code == 200, response.text
    after = response.json()
    assert after["used"] < info["used"] and after["compacted"] and not after["can_compact"]
    assert client.post(url, json=compact).status_code == 409
    short = prompt()
    assert "blue clock" in short and "round dial" in short and "Keep seconds visible." in short
    assert "private reasoning" not in short and len(short) < len(before)
    assert client.get(path).json()["messages"] == original
    restored = client.post(url, json={"action": "restore", "revision": after["revision"]}).json()
    assert restored["used"] == info["used"] and not restored["compacted"]
    assert prompt() == before
    assert client.get(path).json()["messages"] == original
    say(client, path, "New work", asked=Asked(do="hand_over", clean=True))
    assert client.post(url, json=compact).status_code == 409
    assert not client.get(url).json()["can_compact"]


def test_long_tool_run_drops_only_earlier_complete_groups() -> None:
    from test_conversation import message, session, step
    from hypergravity_server.models import CatalogSnapshot, Instructions

    history = [
        message("user", "Use the green dial.", instructions=Instructions(text="Project rule"),
                catalog=CatalogSnapshot(text="Current skills")),
        *(step(i, 1300) for i in range(8)),
        message("assistant", "Finished."),
    ]
    for i, item in enumerate(history):
        item.id = f"m{i}"
    view = session()
    view.context_cut = conversation.next_context_cut(history, 0)
    assert view.context_cut and conversation.context_start(history, view.context_cut) == 8
    short = conversation.write_out(view, history, modes=MODE_INSTRUCTIONS, room=32768)
    assert "Project rule" in str(short) and "Current skills" in str(short) and "green dial" in str(short)
    assert "thought 0" not in str(short)
    assert [line["tool_call_id"] for line in short if line["role"] == "tool"] == ["c7"]
    assert [call["id"] for line in short for call in line.get("tool_calls", [])] == ["c7"]
    assert len(history) == 10
    assert conversation.compacted(history, "deleted-boundary") == history


def test_previous_compaction_cannot_cross_a_clean_handover() -> None:
    from test_conversation import message, session
    history = [message("user", "left behind"), message("assistant", "old answer"),
               message("user", "fresh", asked=Asked(do="hand_over", clean=True))]
    history[0].id, history[1].id, history[2].id = "old", "cut", "new"
    view = session()
    view.context_cut = "cut"
    prompt = str(conversation.write_out(view, history, modes=MODE_INSTRUCTIONS, room=8192))
    assert "fresh" in prompt and "left behind" not in prompt and "old answer" not in prompt
