"""The request that goes out is the one the person just reviewed."""

from __future__ import annotations

import io
import json
from typing import Any

import httpx
import pytest

from hypergravity_server.hyg.__main__ import read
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
