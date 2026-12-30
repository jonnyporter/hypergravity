"""Terminal actions use the same requests as the apps. No installed helper is contacted."""

from __future__ import annotations

import io
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from office import client, own_surroundings  # noqa: F401
from hyg_review import with_preview

from support.rights import is_private
from hypergravity_server.hyg.confirm import NotConfirmed

from hypergravity_server.hyg.__main__ import HELP, main, read
from hypergravity_server.hyg.commands import Desk
from hypergravity_server.hyg.mac import HygProblem, Mac
from hypergravity_server.hyg.more import _ROUTES, help_for
from hypergravity_server.hyg.screen import Keyboard, Screen


async def request(*args: str) -> httpx.Request:
    seen = []

    def reply(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/sessions" and req.method == "GET":
            return httpx.Response(200, json={"sessions": [
                {"id": "abc123", "updated_at": "today", "workspace_path": str(Path.cwd()), "title": "Example"},
            ]})
        seen.append(req)
        return httpx.Response(200, json={"ok": True})

    _, options, command = read([*args, "--json"])
    out = io.StringIO()
    client = httpx.AsyncClient(transport=httpx.MockTransport(with_preview(reply)), base_url="http://test")
    async with Mac("http://test", "test", client=client) as mac:
        assert await command(Desk(mac, Screen(out, io.StringIO()), None, options)) == 0
    assert json.loads(out.getvalue()) == {"ok": True}
    assert len(seen) == 1
    return seen[0]


async def test_reads(tmp_path: Path) -> None:
    req = await request("files", "words", "--query", "two words", "-C", str(tmp_path), "--whole", "true")
    assert dict(req.url.params) == {"project": str(tmp_path.resolve()), "query": "two words", "whole": "true"}
    req = await request("session", "file", "--session", "abc1", "--path", "a b")
    assert req.url.path == "/api/sessions/abc123/file" and req.url.params["path"] == "a b"
    assert (await request("workers", "runs", "--days", "4")).url.params["days"] == "4"
    assert (await request("models", "loading")).url.path == "/api/models/loading"


def test_read_usage(capsys: pytest.CaptureFixture[str]) -> None:
    assert max(map(len, HELP.splitlines())) <= 78
    for route in _ROUTES:
        usage = help_for(route.name.split()) or ""
        assert route.name in usage and max(map(len, usage.splitlines())) <= 78
    assert main(["help", "files"]) == 0
    assert "--query" in capsys.readouterr().out
    for line in ("session file", "files words --whole maybe", "servers show ..", "servers show a/b"):
        with pytest.raises(HygProblem, match="hyg help"):
            read(line.split())


async def test_terminal_log() -> None:
    def reply(req: httpx.Request) -> httpx.Response:
        assert req.url.params["tail_bytes"] == "50"
        return httpx.Response(200, content=b"abc\x1b[31m")

    _, options, command = read(["terminals", "log", "foo", "--tail-bytes", "50"])
    out = io.StringIO()
    client = httpx.AsyncClient(transport=httpx.MockTransport(with_preview(reply)), base_url="http://test")
    async with Mac("http://test", "test", client=client) as mac:
        assert await command(Desk(mac, Screen(out, io.StringIO()), None, options)) == 0
    assert "abc" in out.getvalue() and "\x1b" not in out.getvalue()


async def test_raw_file_is_binary() -> None:
    def reply(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/api/files/raw"
        assert req.url.params["path"] == "file.bin"
        return httpx.Response(200, content=b"\x00\xff")

    _, args, command = read(["files", "raw", "--path", "file.bin"])
    client = httpx.AsyncClient(transport=httpx.MockTransport(reply), base_url="http://test")
    out = io.TextIOWrapper(io.BytesIO())
    async with Mac("http://test", "test", client=client) as mac:
        assert await command(Desk(mac, Screen(out, io.StringIO()), None, args)) == 0
        assert out.buffer.getvalue() == b"\x00\xff"
        with pytest.raises(HygProblem, match="Redirect"):
            await command(Desk(mac, Screen(io.StringIO(), io.StringIO()), None, args))


async def test_session_and_review() -> None:
    with pytest.raises(NotConfirmed, match="--yes"):
        await request("session", "delete", "--session", "abc1")
    req = await request("comments", "add", "--session", "abc1", "--line", "3", "--path", "a b", "--body", "Check", "--yes")
    assert req.url.path == "/api/sessions/abc123/comments"
    assert json.loads(req.content) == {"path": "a b", "line": 3, "body": "Check"}
    req = await request("session", "delete", "--session", "abc1", "--yes")
    assert req.method == "DELETE" and req.url.params["undo"] == "true"
    req = await request("session", "restore", "abc123", "--yes")
    assert req.url.path == "/api/sessions/abc123/undo-delete"
    req = await request("parts", "include", "--path", "a", "--part-id", "x", "--included", "false", "--yes")
    assert json.loads(req.content)["included"] is False
    req = await request("requests", "act", "merge", "--head-sha", "abcd", "--yes")
    assert req.url.path == "/api/sessions/abc123/request/merge"
    assert json.loads(req.content) == {"head_sha": "abcd"}


async def test_project(tmp_path: Path) -> None:
    req = await request("issues", "edit", "72", "-C", str(tmp_path), "--labels", "a", "--labels", "b", "--yes")
    assert req.method == "PATCH" and req.url.path == "/api/project/issues/72"
    assert json.loads(req.content) == {"labels": ["a", "b"], "path": str(tmp_path.resolve())}
    assert (await request("workers", "runs", "--days", "4")).url.params["days"] == "4"


def test_usage(capsys: pytest.CaptureFixture[str]) -> None:
    assert max(map(len, HELP.splitlines())) <= 78
    for route in _ROUTES:
        usage = help_for(route.name.split()) or ""
        assert route.name in usage and max(map(len, usage.splitlines())) <= 78
    assert main(["help", "parts"]) == 0
    assert "--part-id" in capsys.readouterr().out
    for line in ("session delete", "session delete --yes", "comments delete .. --yes", "groups edit x --yes",
                 "comments edit a/b --body something --yes", "session send --unexpected private"):
        with pytest.raises(HygProblem) as error:
            read(line.split())
        assert "hyg help" in str(error.value) and "private" not in str(error.value)


async def test_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    req = await request("files", "words", "--query", "two words", "-C", str(tmp_path), "--whole", "true")
    assert dict(req.url.params) == {"project": str(tmp_path.resolve()), "query": "two words", "whole": "true"}
    req = await request("files", "restore", "gone", "--session", "abc1", "--yes")
    assert dict(req.url.params) == {"session": "abc123"}
    assert req.url.path == "/api/files/dropped/gone/back"
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(b"one\r\ntwo")))
    req = await request("files", "save", "--path", "x", "--based-on", "abc", "--yes")
    assert json.loads(req.content) == {"text": "one\r\ntwo", "path": "x", "based_on": "abc"}


async def test_private(monkeypatch: pytest.MonkeyPatch) -> None:
    async def read_key(label: str) -> str:
        return "example-private"

    monkeypatch.setattr("hypergravity_server.hyg.more._private_input", read_key)
    req = await request("secret", "answer", "first", "--yes")
    assert json.loads(req.content) == {"value": "example-private"}
    req = await request("secret", "answer", "second", "--refuse", "true", "--yes")
    assert json.loads(req.content) == {"refused": True}
    with pytest.raises(HygProblem) as exc:
        read(["secret", "answer", "first", "--value", "example-private", "--yes"])
    assert "example-private" not in str(exc.value)


async def test_devices_and_connections(monkeypatch: pytest.MonkeyPatch) -> None:
    req = await request("devices", "edit", "phone", "--rights", "look", "--allow-terminal", "false", "--yes")
    assert json.loads(req.content) == {"rights": "look", "allow_terminal": False}
    req = await request("places", "uninstall", "one", "--yes")
    assert req.url.params["confirmed"] == "true"
    req = await request("rules", "delete", "one", "--yes")
    assert json.loads(req.content) == {"confirm": True}
    req = await request("models", "set", "--folder", "/new", "--idle-minutes", "3", "--yes")
    assert json.loads(req.content) == {"folder": "/new", "idle_minutes": 3}
    req = await request("servers", "edit", "x", "--args", "foo", "--args", "bar", "--yes")
    assert json.loads(req.content) == {"args": ["foo", "bar"]}


async def test_hook_key_only_in_new_file(tmp_path: Path) -> None:
    count = 0

    def reply(req: httpx.Request) -> httpx.Response:
        nonlocal count
        count += 1
        return httpx.Response(200, json={"webhook_secret": "private", "id": "one"})

    key = tmp_path / "hook"
    _, args, command = read(["rules", "rotate", "one", "--key-file", str(key), "--yes", "--json"])
    client = httpx.AsyncClient(transport=httpx.MockTransport(with_preview(reply)), base_url="http://test")
    out = io.StringIO()
    async with Mac("http://test", "test", client=client) as mac:
        desk = Desk(mac, Screen(out, io.StringIO()), None, args)
        args.yes = False
        with pytest.raises(NotConfirmed, match="--yes"):
            await command(Desk(mac, desk.screen, None, args))
        assert not key.exists() and count == 0
        args.yes = True
        assert await command(Desk(mac, desk.screen, None, args)) == 0
        assert json.loads(out.getvalue()) == {"id": "one"}
        assert key.read_text() == "private" and is_private(key)
        with pytest.raises(HygProblem):
            await command(desk)
        assert count == 1


async def test_session_destination_and_image(tmp_path: Path) -> None:
    with pytest.raises(HygProblem):
        read(["session", "send", "--content", "hello"])
    source = tmp_path / "photo.png"
    source.write_bytes(b"\x89PNG\r\n\x1a\n")
    req = await request("session", "send", "--session", "abc1", "--image", str(source))
    assert req.url.path == "/api/sessions/abc123/messages"
    assert json.loads(req.content) == {"images": ["data:image/png;base64,iVBORw0KGgo="]}
    source.write_text("private")
    with pytest.raises(HygProblem, match="PNG"):
        await request("session", "send", "--session", "abc1", "--image", str(source))


async def test_real_files_and_undo(client: TestClient, tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    client.post("/api/sessions", json={"workspace_path": str(project)}).raise_for_status()

    def reply(req: httpx.Request) -> httpx.Response:
        result = client.request(req.method, req.url.raw_path.decode(), content=req.content,
                                headers={k: v for k, v in req.headers.items() if k.startswith("x-hypergravity-") or k == "content-type"})
        result.raise_for_status()
        return httpx.Response(result.status_code, content=result.content)

    async def run(*args: str) -> dict:
        _, options, command = read(["files", *args, "-C", str(project), "--json"])
        out = io.StringIO()
        connection = httpx.AsyncClient(transport=httpx.MockTransport(reply), base_url="http://test")
        async with Mac("http://test", "test", client=connection) as mac:
            assert await command(Desk(mac, Screen(out, io.StringIO()), None, options)) == 0
        return json.loads(out.getvalue())

    await run("new", "--path", "notes", "--text", "Hello")
    with pytest.raises(NotConfirmed):
        await run("delete", "--path", "notes")
    assert (project / "notes").read_text() == "Hello"
    deleted = await run("delete", "--path", "notes", "--yes")
    assert not (project / "notes").exists()
    await run("undo", "--undo", deleted["undo"])
    assert (project / "notes").read_text() == "Hello"


@pytest.mark.parametrize("argv", [
    ["session", "reset-care", "--session", "abc123"],
    ["endpoints", "edit", "one", "--clear-key", "true"],
    ["endpoints", "edit", "one", "--replace-key", "true"],
])
async def test_one_question_with_the_helper_facts(argv: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[str] = []

    class Keys(Keyboard):
        async def key(self, allowed: str, *, wait: float = 0.6) -> str:
            events.append("asked")
            return "y"

    async def secret(label: str) -> str:
        return "test-only"

    def reply(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/sessions":
            return httpx.Response(200, json={"sessions": [
                {"id": "abc123", "updated_at": "today", "workspace_path": str(Path.cwd()), "title": "Example"},
            ]})
        if req.url.path == "/api/sure":
            events.append("preview")
            return httpx.Response(200, json={"required": True, "title": "Continue?", "facts": ["Example"], "code": "one"})
        assert req.headers["X-Hypergravity-Code"] == "one"
        events.append("sent")
        return httpx.Response(200, json={"ok": True})

    monkeypatch.setattr("hypergravity_server.hyg.more._private_input", secret)
    _, args, command = read(argv)
    connection = httpx.AsyncClient(transport=httpx.MockTransport(reply), base_url="http://test")
    async with Mac("http://test", "test", client=connection) as mac:
        assert await command(Desk(mac, Screen(io.StringIO(), io.StringIO()), Keys(-1), args)) == 0
    assert events == ["preview", "asked", "sent"]


async def test_private_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    async def secret(label: str) -> str:
        return "test-only"

    monkeypatch.setattr("hypergravity_server.hyg.more._private_input", secret)
    req = await request("servers", "key", "one", "--env", "MY_TOKEN", "--yes")
    assert json.loads(req.content) == {"env": {"MY_TOKEN": "test-only"}}
    req = await request("servers", "key", "one", "--header", "Authorization", "--yes")
    assert json.loads(req.content) == {"header": "Authorization", "value": "test-only"}
    for action in (["web", "key"], ["hosts", "token", "git"]):
        with pytest.raises(NotConfirmed):
            await request(*action, "--clear", "true")
        req = await request(*action, "--clear", "true", "--yes")
        assert json.loads(req.content) == {"clear": True}
    with pytest.raises(HygProblem):
        read(["servers", "key", "one", "--header", "Name", "--env", "KEY"])
    with pytest.raises(HygProblem, match="key-file"):
        read(["rules", "edit", "one", "--spec", '{"when":{"kind":"webhook"}}', "--expected-hash", "123"])


async def test_cancelling_rotation_never_creates_a_file(tmp_path: Path) -> None:
    key = tmp_path / "key"

    def reply(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/api/sure" and not key.exists()
        return httpx.Response(200, json={"required": True, "title": "Rotate?", "facts": [], "code": "receipt"})

    _, args, command = read(["rules", "rotate", "one", "--key-file", str(key)])
    connection = httpx.AsyncClient(transport=httpx.MockTransport(reply), base_url="http://test")
    async with Mac("http://test", "test", client=connection) as mac:
        with pytest.raises(NotConfirmed):
            await command(Desk(mac, Screen(io.StringIO(), io.StringIO()), None, args))
    assert not key.exists()


async def test_empty_options_still_send_a_body() -> None:
    for argv in (["environment", "make"], ["environment", "restore", "one"],
                 ["simulators", "boot"], ["terminals", "excerpt", "one"]):
        req = await request(*argv, "--yes")
        assert json.loads(req.content) == {}
    with pytest.raises(HygProblem):
        read(["simulators", "tap", "one", "--x", "nan", "--y", "1"])


async def test_paste_reports_unsaved_names_and_never_values(monkeypatch: pytest.MonkeyPatch) -> None:
    async def secret(label: str) -> str:
        return "KEY=private"

    def answer(req: httpx.Request) -> httpx.Response:
        assert json.loads(req.content) == {"text": "KEY=private", "path": ".env"}
        return httpx.Response(200, json={"saved": [], "would_change": ["KEY"], "env": {"value": "private"}})

    monkeypatch.setattr("hypergravity_server.hyg.more._private_input", secret)
    _, options, command = read(["environment", "paste", "--path", ".env", "--json"])
    connection = httpx.AsyncClient(transport=httpx.MockTransport(answer), base_url="http://test")
    out, err = io.StringIO(), io.StringIO()
    async with Mac("http://test", "test", client=connection) as mac:
        assert await command(Desk(mac, Screen(out, err), None, options)) == 1
    assert json.loads(out.getvalue())["would_change"] == ["KEY"]
    assert "--replaces NAME" in err.getvalue()
    assert "private" not in out.getvalue() + err.getvalue()
