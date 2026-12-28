import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from test_server import (
    MockLMStudioClient,
    StreamEvent,
    _auth_headers,
    _make_test_app,
    _receive_until,
    workspace,
)


def test_edit_and_interrupt_in_place(tmp_path: Path, workspace: Path) -> None:
    mock = MockLMStudioClient(
        loaded_models=["muse-glimmer-1.5-30b-mlx"],
        turn_gates={0: asyncio.Event()},
        scripted_turns=[
            [StreamEvent(kind="content_delta", text="Writing"), StreamEvent(kind="done", finish_reason="stop")],
            [StreamEvent(kind="content_delta", text="Changed"), StreamEvent(kind="done", finish_reason="stop")],
        ],
    )
    app, _, _ = _make_test_app(tmp_path, workspace, mock_lm=mock)
    with TestClient(app, headers=_auth_headers()) as client:
        sid = client.post("/api/sessions", json={"workspace_path": str(workspace)}).json()["id"]
        with client.websocket_connect(f"/ws/sessions/{sid}", headers=_auth_headers()) as ws:
            ws.send_json({"type": "send_message", "content": "Write an essay"})
            _receive_until(ws, lambda e: e["type"] == "content_delta")
            ws.send_json({"type": "steer", "content": "Shorter", "mode": "queue"})
            queued = _receive_until(ws, lambda e: e["type"] == "steer_queued")[-1]["steer"]
            path = f"/api/sessions/{sid}/steers/{queued['id']}"
            for invalid in ("  ", "-----BEGIN PRIVATE KEY-----"):
                body = {"original": "Shorter", "content": invalid}
                assert client.patch(path, json=body).status_code == 409
            edit = {"original": "Shorter", "content": "Three lines"}
            assert client.patch(path, json=edit).status_code == 200
            changed = _receive_until(ws, lambda e: e["type"] == "steer_queued")[-1]["steer"]
            assert changed == {**queued, "content": "Three lines"}
            assert client.patch(path, json=edit).status_code == 409
            assert client.get(f"/api/sessions/{sid}").json()["queued_steers"] == [changed]
            now = {"original": "Three lines", "interrupt": True}
            assert client.patch(path, json=now).status_code == 200
            events = _receive_until(ws, lambda e: e["type"] == "status" and e["state"] == "idle")
            assert [e["steer_id"] for e in events if e["type"] == "steer_applied"] == [queued["id"]]
            assert client.patch(path, json=now).status_code == 409
            messages = client.get(f"/api/sessions/{sid}").json()["messages"]
            assert [m["content"] for m in messages if m["role"] == "steer"] == ["Three lines"]


def test_reorder_is_atomic_and_applies_in_the_new_order(tmp_path: Path, workspace: Path) -> None:
    gate = asyncio.Event()
    mock = MockLMStudioClient(
        loaded_models=["muse-glimmer-1.5-30b-mlx"],
        turn_gates={0: gate},
        scripted_turns=[
            [StreamEvent(kind="content_delta", text="Writing"), StreamEvent(kind="done", finish_reason="stop")],
            [StreamEvent(kind="content_delta", text="Done"), StreamEvent(kind="done", finish_reason="stop")],
        ],
    )
    app, _, _ = _make_test_app(tmp_path, workspace, mock_lm=mock)
    with TestClient(app, headers=_auth_headers()) as client:
        sid = client.post("/api/sessions", json={"workspace_path": str(workspace)}).json()["id"]
        with client.websocket_connect(f"/ws/sessions/{sid}", headers=_auth_headers()) as ws:
            ws.send_json({"type": "send_message", "content": "Write"})
            _receive_until(ws, lambda e: e["type"] == "content_delta")
            ids = []
            for content in ("One", "Two", "Three"):
                ws.send_json({"type": "steer", "content": content, "mode": "queue"})
                item = _receive_until(ws, lambda e: e["type"] == "steer_queued")[-1]["steer"]
                assert item["queue_group"] == "turn"
                ids.append(item["id"])
            path = f"/api/sessions/{sid}/steers/{ids[2]}"
            move = {"group": "turn", "order": ids, "target": ids[0]}
            for invalid in ({"group": "paused"}, {"target": "missing"}, {"order": ids[1:]}):
                assert client.patch(path, json=move | invalid).status_code == 409
            assert client.patch(path, json=move).status_code == 200
            event = _receive_until(ws, lambda e: e["type"] == "steers_reordered")[-1]
            assert event["ids"] == [ids[2], ids[0], ids[1]]
            assert client.patch(path, json=move).status_code == 409
            queue = client.get(f"/api/sessions/{sid}").json()["queued_steers"]
            assert [item["content"] for item in queue] == ["Three", "One", "Two"]
            client.portal.call(gate.set)
            events = _receive_until(ws, lambda e: e["type"] == "status" and e["state"] == "idle")
            assert [e["steer_id"] for e in events if e["type"] == "steer_applied"] == event["ids"]
