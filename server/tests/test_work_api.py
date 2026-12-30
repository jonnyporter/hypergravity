"""The Mac, phone and terminal send the same snapshots for a project merge."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient
from office import client, make_repo, own_surroundings  # noqa: F401

from hypergravity_server.hyg.__main__ import read
from hypergravity_server.hyg.commands import DONE, FAILED, Desk


def test_read_validate_and_cancel_the_project_queue(client: TestClient, tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "project")
    url = "/api/project/merge-all"
    path = {"path": str(repo)}
    queue = client.get(url, params=path)
    assert queue.status_code == 200 and queue.json()["eligible"] == []
    request = {**path, "target": "main", "sessions": [{"id": "unknown", "tip": "old", "tree": "old"}]}
    answer = client.post(url, json=request)
    assert answer.status_code == 409 and answer.json()["eligible"] == [] and answer.json()["reasons"]["unknown"]
    assert client.post(url, json={**request, "auto_resolve": "true"}).status_code == 422
    cancelled = client.delete(url, params={**path, "batch_id": "wrong"})
    assert cancelled.status_code == 200 and cancelled.json() == {"cancelled": [], "finishing": []}
    assert client.get(url, params=path).json() == queue.json()


@pytest.mark.parametrize("as_json", [True, False])
async def test_terminal_only_merges_the_tasks_that_were_shown(tmp_path: Path, as_json: bool) -> None:
    options = ["--json"] if as_json else []
    name, args, command = read(["land", "--all", "--no-resolve", *options])
    assert name == "land"
    rows = [{"session_id": "a", "title": "First", "tip": "a1", "tree": "a2"}]
    project = {"target": "main", "merge_queue": {"eligible": rows}}
    mac = AsyncMock()
    mac.get.side_effect = [project, project, {
        "batch_id": "b", "state": "halted", "reason": "Checks failed",
        "items": [{"session_id": "a", "line": "Combined check failed"}],
    }, {"sessions": []}]
    mac.post.return_value = {"batch_id": "b", "queued": ["a"]}
    args.folder = str(tmp_path)
    keyboard = AsyncMock()
    keyboard.key.side_effect = ["n", "y"]
    desk = Desk(mac, Mock(), keyboard, args)
    assert await command(desk) == FAILED
    desk.screen.say.assert_any_call("First")
    mac.post.assert_not_awaited()
    assert await command(desk) == FAILED
    assert keyboard.key.await_count == 2
    mac.post.assert_awaited_once()
    assert mac.post.await_args.args == ("/api/project/merge-all", {
        "path": str(tmp_path), "target": "main", "sessions": [{"id": "a", "tip": "a1", "tree": "a2"}],
        "auto_resolve": False,
    })
    assert "Checks failed" in desk.screen.tell.call_args.args[0]
    if as_json:
        assert json.loads(desk.screen.tell.call_args.args[0])["stopped"] == {"a": "Combined check failed"}
    else:
        desk.screen.tell.assert_any_call("First  Combined check failed")


@pytest.mark.parametrize(("argv", "url", "result"), [
    (["pr", "--list", "mine"], "/api/project/requests", {"requests": []}),
    (["issue", "rate", "limit"], "/api/project/issues", {"issues": []}),
    (["why", "a.txt:5"], "/api/project/why-line", {"origins": [{"kind": "git"}]}),
])
async def test_terminal_project_reads(argv: list[str], url: str, result: dict, tmp_path: Path) -> None:
    _, args, command = read([*argv, "--json"])
    mac = AsyncMock()
    mac.get.return_value = result
    desk = SimpleNamespace(args=args, mac=mac, folder=tmp_path, screen=Mock())
    assert await command(desk) == DONE
    assert mac.get.await_args.args == (url,)
    assert mac.get.await_args.kwargs["params"]["path"] == str(tmp_path)
    mac.post.assert_not_awaited()


def test_hook_decision_reaches_the_waiting_git_route(client: TestClient, tmp_path: Path) -> None:
    import time
    from concurrent.futures import ThreadPoolExecutor

    from test_work_hooks import install

    root = make_repo(tmp_path / "hooks")
    session = client.post("/api/sessions", json={"workspace_path": str(root), "own_copy": True}).json()
    folder = Path(session["workspace_path"])
    (folder / "story").write_text("New work")
    (folder / "build").mkdir(exist_ok=True)
    hook, sha = install(root, "echo trusted >> build/ran")
    url = f"/api/sessions/{session['id']}"
    with ThreadPoolExecutor(max_workers=1) as worker:
        pending = worker.submit(client.post, url + "/git/commit", json={"message": "Add story"})
        deadline = time.monotonic() + 15
        while not (asks := client.get(url).json()["pending_approvals"]) and time.monotonic() < deadline:
            if pending.done():
                pytest.fail(pending.result().text)
            time.sleep(0.05)
        assert len(asks) == 1 and asks[0]["hook_sha256"] == sha
        answer = "/api/approvals/" + asks[0]["id"]
        assert client.post(answer, json={"decision": "approve_hook", "hook_sha256": "0" * 64}).status_code == 409
        assert not (folder / "build/ran").exists()
        assert client.post(answer, json={"decision": "approve_hook", "hook_sha256": sha}).status_code == 200
        result = pending.result(timeout=15)
        assert result.status_code == 200 and len(result.json()["commit"]) == 40
    assert (folder / "build/ran").read_text() == "trusted\n"
    assert client.get(url).json()["pending_approvals"] == []
    assert client.patch("/api/project", params={"path": str(root)}, json={"revoke_hooks": [hook.name]}).status_code == 200


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no foreground group. Its console is in test_hyg_console")
def test_a_confirmation_needs_a_foreground_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    from hypergravity_server.hyg.screen import Keyboard

    with monkeypatch.context() as patch:
        def denied(*args: object) -> int:
            raise PermissionError

        patch.setattr(os, "open", denied)
        patch.setattr(os, "isatty", lambda _: False)
        assert Keyboard.find() is None
        patch.setattr(os, "isatty", lambda fd: fd == 0)
        patch.setattr(os, "tcgetpgrp", lambda _: os.getpgrp() + 1)
        assert Keyboard.find() is None
        patch.setattr(os, "tcgetpgrp", lambda _: os.getpgrp())
        keyboard = Keyboard.find()
        assert keyboard
        keyboard.close()
