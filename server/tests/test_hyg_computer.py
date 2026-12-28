"""hyg shows private work only in words, and answers the question that was shown."""

from __future__ import annotations

import io
import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from hyg_review import with_preview
from test_computer_session import KEY, Helper, helper, stage  # noqa: F401

from hypergravity_server.computer import asking
from hypergravity_server.computer.kinds import App
from hypergravity_server.hyg import computer
from hypergravity_server.hyg.__main__ import HELP, read
from hypergravity_server.hyg.commands import Desk
from hypergravity_server.hyg.confirm import Review
from hypergravity_server.hyg.follow import Follower
from hypergravity_server.hyg.mac import HygProblem, Mac
from hypergravity_server.hyg.screen import Screen
from hypergravity_server.stakes import Outside

APP = App("example.invoice", "Invoices")
SID = "abc123"
SESSION = f"/api/sessions/{SID}"
PATH = f"{SESSION}/computer"
STEP = {"n": 3, "call": "tc", "app": APP.as_data(), "line": "Pressed Add", "pictures": {"after": "private.jpg"}}
WORK = {"words": "One left", "items": [{"text": "April", "state": "open", "note": "Check total"}]}
GRANT = "files example.invoice /Users/Example/Two words"
WAIT = {"id": "q1", "tool_call_id": "who", "question": "Sign in", "options": ["Go on"], "allow_custom": False}


def approval(body: dict[str, Any]) -> dict[str, Any]:
    return {"id": "ask1", "tool_name": "app_look", "tool_call_id": "tc", "arguments_json": json.dumps(body)}


class Terminal:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, Any]] = []
        self.mac = Mac("http://test", "key", client=httpx.AsyncClient(base_url="http://test", transport=httpx.MockTransport(with_preview(self.reply))))

    def reply(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.sent.append((request.method, path, json.loads(request.content) if request.content else dict(request.url.params)))
        if path == "/api/sessions":
            data = {"sessions": [{"id": SID, "title": "Costs", "updated_at": "today"}]}
        elif path == SESSION:
            data = {"pending_approvals": [approval(asking.use_app(APP))], "pending_questions": [WAIT],
                    "messages": [{"tool_calls": [{"id": "who", "name": "hand_over"}]}]}
        elif path in ("/api/computer", "/api/computer/permissions"):
            data = {"is_there": True, "is_on": True, "asks": "serious", "permissions": [{"name": "accessibility", "text": "Let it read.", "is_needed": True}]}
        elif path == "/api/computer/apps":
            data = {"apps": [APP.as_data()]}
        elif path in (PATH, PATH + "/allowed/" + APP.id, PATH + "/allowed/" + GRANT):
            data = {"is_on": True, "steps": [STEP], "work_list": WORK, "now": "Filling in",
                    "allowed": [{"line": "Files", "what": GRANT, "until": "session"}]}
        else:
            assert path in ("/api/approvals/ask1", "/api/questions/q1")
            data = {}
        return httpx.Response(200, json=data)

    async def run(self, *args: str) -> str:
        name, options, action = read(["computer", "--yes", *args])
        assert name == "computer"
        out = io.StringIO()
        assert await action(Desk(self.mac, Screen(out=out, err=io.StringIO()), None, options)) == 0
        return out.getvalue()


@pytest.fixture
async def terminal() -> AsyncIterator[Terminal]:
    here = Terminal()
    async with here.mac:
        yield here


async def test_permissions_and_switch(terminal: Terminal) -> None:
    assert "hyg computer" in HELP
    shown = await terminal.run()
    assert "accessibility  needed" in shown and "On" in shown.splitlines()[0]
    for switch in ("--on", "--off"):
        await terminal.run("--all", switch)
        assert terminal.sent[-1] == ("PATCH", "/api/computer", {"is_on": switch == "--on"})
    assert await terminal.run("--ask", "screen")
    assert terminal.sent[-1] == ("POST", "/api/computer/permissions", {"ask": "screen"})
    for asks in ("each", "serious", "never"):
        assert "Asks only before serious steps" in await terminal.run("--asks", asks)
        assert terminal.sent[-1] == ("PATCH", "/api/computer", {"asks": asks})
    assert "Invoices" in await terminal.run("--apps", "In")
    assert terminal.sent[-1] == ("GET", "/api/computer/apps", {"search": "In"})
    for switch in ("--on", "--off"):
        await terminal.run("Costs", switch)
        assert terminal.sent[-1] == ("PATCH", PATH, {"is_on": switch == "--on"})
    for project in ([], ["--project"]):
        await terminal.run("abc", "--allow", APP.id, *project)
        assert terminal.sent[-1] == ("PUT", PATH + "/allowed/" + APP.id, {"until": "project" if project else "session"})
    await terminal.run(SID, "--revoke", GRANT)
    assert terminal.sent[-1] == ("DELETE", PATH + "/allowed/" + GRANT, {})


async def test_computer_session_and_answers(terminal: Terminal) -> None:
    shown = await terminal.run(SID, "--last", "5")
    assert terminal.sent[-1] == ("GET", PATH, {"last": "5"})
    for part in ("Filling in", GRANT, "Pressed Add", "April", "Check total", "One left", "--answer ask1 approve_session", "--go-on q1"):
        assert part in shown
    assert "private.jpg" not in shown
    await terminal.run(SID, "--answer", "ask1", "approve_session")
    assert terminal.sent[-1] == ("POST", "/api/approvals/ask1", {"decision": "approve_session"})
    await terminal.run(SID, "--go-on", "q1")
    assert terminal.sent[-1] == ("POST", "/api/questions/q1", {"answer": "Go on"})


async def test_go_on_answers_with_the_option_in_the_question(terminal: Terminal, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(WAIT, "purpose", "computer_continue")
    monkeypatch.setitem(WAIT, "options", ["Weiter"])
    await terminal.run(SID, "--go-on", "q1")
    assert terminal.sent[-1] == ("POST", "/api/questions/q1", {"answer": "Weiter"})


@pytest.mark.parametrize("args", [
    ["--answer", "other", "approve"], ["--answer", "ask1", "approve_hook"], ["--answer", "q1", "go-on"],
    ["--go-on", "ask1"], ["--on", "--off"], ["--all"], ["--all", "--on"], ["--project"], ["--allow", ".."], ["--last", "2001"], ["--ask", "screen"],
])
async def test_a_mistake_grants_nothing(terminal: Terminal, args: list[str]) -> None:
    with pytest.raises(HygProblem):
        await terminal.run(SID, *args)
    assert all(method == "GET" for method, _, _ in terminal.sent)


async def test_watch_shows_the_whole_question_and_only_its_choices(terminal: Terminal) -> None:
    class Keys:
        async def key(self, allowed: str) -> str:
            if allowed == "sn":
                return "s"
            assert allowed == "yn\r\n"
            return "y"

    err = io.StringIO()
    screen, keys = Screen(out=io.StringIO(), err=err), Keys()
    terminal.mac.review = Review(screen, keys)  # type: ignore[arg-type]
    watch = Follower(terminal.mac, screen, keys, SID)  # type: ignore[arg-type]
    watch._take({"type": "computer_step", "step": STEP})
    watch._take({"type": "work_list_updated", **WORK})
    site = asking.use_site("shop.test", APP, {"title": "Order", "site": "shop.test", "address": "https://shop.test/pay"},
                           [Outside("Mail", "Invoice\napprove \x1b[2J\u202e")])
    await watch._approve(approval(site))
    shown = err.getvalue()
    assert "Continue?" in shown
    assert all(text in shown for text in ("April", "Pressed Add", "https://shop.test/pay", "Order", "Invoice approve", "In this session"))
    assert "\x1b" not in shown and "\u202e" not in shown
    assert terminal.sent == [("POST", "/api/approvals/ask1", {"decision": "approve_session"})]


async def test_a_noninteractive_watch_never_decides(terminal: Terminal) -> None:
    err = io.StringIO()
    watch = Follower(terminal.mac, Screen(out=io.StringIO(), err=err), None, SID)
    script = asking.run_script([APP], 'tell application "Invoices"\n  save\nend tell', [])
    await watch._approve(approval(script))
    assert "  |   save\n  | end tell" in err.getvalue()
    await watch._answer(WAIT)
    assert not terminal.sent
    question = {"kind": "step", "writes": "line 1\nline 2", "fields": [{"name": "Total", "value": "10.00"}]}
    details, choices = computer.question(approval(question))
    assert "Total  10.00" in details and "  | line 2" in details and not choices


async def test_a_terminal_can_prepare_and_decline_a_step(helper: Helper) -> None:
    def request(asked: httpx.Request) -> httpx.Response:
        assert "picture" not in asked.url.path
        response = helper.client.request(asked.method, asked.url.raw_path.decode(), headers={**KEY, **{k: v for k, v in asked.headers.items() if k.startswith("x-hypergravity-")}}, json=json.loads(asked.content or b"null"))
        return httpx.Response(response.status_code, content=response.content)

    client = httpx.AsyncClient(base_url="http://test", transport=httpx.MockTransport(request))
    async with Mac("http://test", "key", client=client) as mac:
        async def run(*words: str) -> str:
            _, args, action = read(["computer", "--yes", helper.id, *words])
            out = io.StringIO()
            assert await action(Desk(mac, Screen(out=out, err=io.StringIO()), None, args)) == 0
            return out.getvalue()

        assert "On" in await run("--on")
        helper.says("Send it")
        first = helper.question("app_look")
        assert "Use Hands Test?" in await run()
        await run("--answer", first["id"], "approve_session")
        second = helper.question("app_press")
        assert "Press Send in Hands Test?" in await run()
        with pytest.raises(HygProblem):
            await run("--answer", second["id"], "approve_always")
        await run("--answer", second["id"], "reject")
        helper.until(helper.has_ended)
        assert "declined" in await run()
        assert "Off" in await run("--off")
