"""The request that goes out is the one the person just reviewed."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from hypergravity_server import words as texts
from hypergravity_server.hyg import words
from hypergravity_server.hyg.__main__ import read
from hypergravity_server.hyg.commands import Desk
from hypergravity_server.hyg.confirm import CODE, NotConfirmed, Review
from hypergravity_server.hyg.follow import Follower
from hypergravity_server.hyg.mac import HygProblem, Mac
from hypergravity_server.hyg.screen import Keyboard, Screen


class Keys(Keyboard):
    def __init__(self, answers: str) -> None:
        self.answers = answers

    async def key(self, allowed: str, *, wait: float = 0.6) -> str:
        assert wait >= 0.5 and self.answers[0] in allowed
        key, self.answers = self.answers[0], self.answers[1:]
        return key


def preview(code: str) -> dict[str, Any]:
    return dict(required=True, code=code, title="Merge?", action="Merge", facts=["a.txt", "2 additions"],
                checks={"state": "passed", "text": "Tests passed"}, warning="Changed", undo="Can undo")


@pytest.mark.parametrize("yes,keys,expected", [
    (False, None, 3), (False, "\n", 1), (False, "n", 1), (False, "yn", 1),
    (True, None, 3), (False, "yy", 0),
])
async def test_preview(yes: bool, keys: str | None, expected: int) -> None:
    seen: list[str] = []
    body = {"message": "Snow", "k": ["x"]}
    path = "/api/sessions/abc/land"

    def respond(req: httpx.Request) -> httpx.Response:
        assert req.headers["X-Hypergravity-Sure"] == "1"
        if req.url.path == "/api/sure":
            assert json.loads(req.content) == {"method": "POST", "path": path + "?folder=a+b%2Fc", "body": body}
            return httpx.Response(200, json=preview("receipt1"))
        assert req.url.raw_path == (path + "?folder=a+b%2Fc").encode()
        assert json.loads(req.content) == body
        seen.append(req.headers[CODE])
        if len(seen) == 1:
            return httpx.Response(409, json={"sure": preview("receipt2") | {"facts": ["new target"]}})
        return httpx.Response(200, json={"ok": True})

    err = io.StringIO()
    client = httpx.AsyncClient(transport=httpx.MockTransport(respond), base_url="http://test")
    async with Mac("http://test", "test", client=client) as mac:
        mac.review = Review(Screen(io.StringIO(), err), Keys(keys) if keys else None, yes)
        call = mac.post(path, body, params={"folder": "a b/c"})
        if expected:
            with pytest.raises(NotConfirmed) as exc:
                await call
            assert exc.value.status == expected
        else:
            assert await call == {"ok": True}
    shown = err.getvalue()
    assert "receipt" not in shown
    if keys or yes:
        assert shown.index("Changed") < shown.index("a.txt") < shown.index("2 additions") < shown.index("Tests passed")
        assert "Can undo" in shown
    if seen:
        assert "new target" in shown
    if keys:
        assert "[y/N]" in shown
    assert seen == (["receipt1", "receipt2"] if not expected else ["receipt1"] if yes or keys == "yn" else [])


@pytest.mark.parametrize("yes", [False, True])
async def test_restore_shows_what_will_move_aside_after_a_refused_write(tmp_path: Path, yes: bool) -> None:
    sent: list[str] = []
    # With --yes, the first question comes after the refusal. Change the files again during it.
    paths = iter(["a.txt", "b.txt", "new.txt"] if yes else ["a.txt", "a.txt", "new.txt"])
    review = dict(required=True, title="Restore files?", action="Restore", facts=["a.txt"])

    def reply(req: httpx.Request) -> httpx.Response:
        # The updated question must wait for both the file list and the helper's review.
        assert words.PROJECT_PREVIEW_CHANGED not in err.getvalue()
        if req.url.path == "/api/sure":
            return httpx.Response(200, json=dict(review, code="first" if not sent else "third"))
        if req.url.path.endswith("/preview"):
            change = {"path": next(paths), "kind": "removed" if sent else "changed"}
            return httpx.Response(200, json={"changes": [change]})
        assert req.url.path.endswith("/restore")
        sent.append(req.headers[CODE])
        assert sent == ["first"]
        warning = texts.SURE_EXPIRED if yes else texts.SURE_CHANGED
        second = dict(review, code="second", facts=["b.txt" if yes else "new.txt"], warning=warning)
        second["warning_code"] = "expired" if yes else "changed"
        return httpx.Response(409, json={"sure": second})

    flags = ["--yes"] if yes else []
    _, args, action = read(["project", "restore", "one", "-C", str(tmp_path), *flags])
    err = io.StringIO()
    client = httpx.AsyncClient(transport=httpx.MockTransport(reply), base_url="http://test")
    async with Mac("http://test", "test", client=client) as mac:
        with pytest.raises(NotConfirmed) as exc:
            await action(Desk(mac, Screen(io.StringIO(), err), Keys("yn"), args))
        assert exc.value.status == 1
    assert sent == ["first"]
    second = err.getvalue().split("[y/N]")[1]
    assert words.PROJECT_PREVIEW_CHANGED in second
    if yes:
        assert texts.SURE_EXPIRED in err.getvalue()
    assert "new.txt" in second and words.PROJECT_RESTORE_FATES["removed"] in second


@pytest.mark.parametrize("status", [404, 409, 500])
async def test_no_approval_on_error(status: int) -> None:
    seen = []

    def answer(req: httpx.Request) -> httpx.Response:
        seen.append(req.url.path)
        if req.url.path == "/api/sure":
            return httpx.Response(status, json={"detail": "Not Found" if status == 404 else "Unavailable"})
        return httpx.Response(200, json={})

    client = httpx.AsyncClient(transport=httpx.MockTransport(answer), base_url="http://test")
    err = io.StringIO()
    async with Mac("http://test", "test", client=client) as mac:
        mac.review = Review(Screen(io.StringIO(), err), Keys("n"))
        with pytest.raises(NotConfirmed if status == 404 else HygProblem):
            await mac.delete("/api/devices/a")
        assert seen == ["/api/sure"]
        assert ("[y/N]" in err.getvalue()) == (status == 404)


async def test_immediate() -> None:
    def reply(req: httpx.Request) -> httpx.Response:
        assert req.url.path != "/api/sure" and req.headers["X-Hypergravity-Sure"] == "1"
        return httpx.Response(409, json={"detail": "busy"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(reply), base_url="http://test")
    async with Mac("http://test", "test", client=client) as mac:
        with pytest.raises(HygProblem, match="busy"):
            await mac.post("/api/approvals/a", {"decision": "approve"})


def test_yes_is_an_option() -> None:
    assert read(["land", "--yes"])[1].yes
    assert read(["--yes", "push"])[1].yes
    assert read(["run", "--", "--yes"])[1].text == "--yes"


@pytest.mark.parametrize("key,decision", [("\r", "reject"), ("\n", "reject"), ("n", "reject"), ("y", "approve")])
async def test_serious_agent_action_is_a_single_decision(key: str, decision: str) -> None:
    sent = []

    def reply(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/api/approvals/one"
        sent.append(json.loads(req.content))
        return httpx.Response(200, json={})

    err = io.StringIO()
    client = httpx.AsyncClient(transport=httpx.MockTransport(reply), base_url="http://test")
    async with Mac("http://test", "test", client=client) as mac:
        screen = Screen(io.StringIO(), err)
        await Follower(mac, screen, Keys(key), "session")._approve(
            {"id": "one", "tool_name": "run_command", "command": "git push", "serious": True},
        )
    assert err.getvalue().index("git push") < err.getvalue().index("[y/N]")
    assert sent == [{"decision": decision}]


async def test_restore_accepts_the_second_yes_on_a_stable_preview(tmp_path: Path) -> None:
    sent: list[str] = []
    trees = iter(["one", "one", "two", "two"])
    keys = Keys("yy")

    def reply(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/sure":
            return httpx.Response(200, json=preview("first"))
        if req.url.path.endswith("/preview"):
            return httpx.Response(200, json={"tree": next(trees), "changes": [{"path": "a.txt", "kind": "changed"}]})
        assert req.url.path.endswith("/restore")
        sent.append(req.headers[CODE])
        if len(sent) == 1:
            return httpx.Response(409, json={"sure": preview("second")})
        return httpx.Response(200, json={"files": ["a.txt"]})

    _, args, action = read(["project", "restore", "one", "-C", str(tmp_path)])
    client = httpx.AsyncClient(transport=httpx.MockTransport(reply), base_url="http://test")
    async with Mac("http://test", "test", client=client) as mac:
        assert await action(Desk(mac, Screen(io.StringIO(), io.StringIO()), keys, args)) == 0
    assert sent == ["first", "second"]
    assert not keys.answers


def test_mac_session_preference(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import plistlib
    from hypergravity_server.hyg.commands import new_mode

    monkeypatch.setenv("HOME", str(tmp_path))
    assert new_mode() == ("auto", "")
    path = tmp_path / "Library/Preferences/net.oovra.hypergravity.mac.plist"
    path.parent.mkdir(parents=True)
    for mode in ("ask", "plan", "agent", "auto", "bypass", "unknown"):
        path.write_bytes(plistlib.dumps({"LastMode": mode}))
        assert new_mode() == (mode if mode in words.MODES else "auto", "")
    path.write_bytes(b"invalid")
    assert new_mode() == ("auto", "")


async def test_bypass_requires_helper_support_and_a_receipt() -> None:
    from hypergravity_server.hyg.commands import mode_fields

    def reply(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/status":
            return httpx.Response(200, json={})
        assert req.url.path == "/api/sure"
        return httpx.Response(200, json={"required": False})

    async with Mac("http://helper", "key", client=httpx.AsyncClient(
        transport=httpx.MockTransport(reply), base_url="http://helper"
    )) as mac:
        desk = Desk(mac, Screen(io.StringIO(), io.StringIO()), Keys("y"), read(["mode", "bypass"])[1])
        with pytest.raises(HygProblem, match="Update"):
            await mode_fields(desk, "bypass")
        with pytest.raises(NotConfirmed):
            await mac.patch("/api/sessions/abc", {"bypass": True, "agent_mode": "auto"})
