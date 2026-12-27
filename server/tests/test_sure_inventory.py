"""Check that a bypass fails and that cancelling every terminal review stops the write."""

from __future__ import annotations

import io
import json
from unittest.mock import AsyncMock

import httpx
import pytest

from hypergravity_server.hyg.confirm import NotConfirmed, Review
from hypergravity_server.hyg.screen import Keyboard, Screen
from hypergravity_server.hyg.mac import Mac
from tests.contracts import swift_sites
from tests.test_client_inventory import direct_calls, serious_examples, swift_review


def test_unreviewed_swift_write_fails() -> None:
    for name in ["send", "sendStatus", "sendEmpty", "sendMacApp", "transport.send", "direct"]:
        sample = 'try await ' + name + '(method: "POST", path: "/api/sessions/one/land", timeout: 10)'
        [(line, _)] = swift_sites(sample)
        assert swift_review(sample, line, "POST") == (name in {"send", "sendStatus", "sendEmpty"})
    sample = 'try await send(method: "GET", path: "/api/guests")\nraw("POST", "/api/guests")'
    assert not swift_review(sample, 2, "POST")


def test_direct_hyg_write_fails() -> None:
    assert not direct_calls('desk.mac.post("/api/guests")')
    for call in ["httpx.post", "wire.request", "new_client.delete", "mac._http.send", "wire.stream"]:
        assert direct_calls(f'{call}("/api/guests")') == [call]


@pytest.mark.parametrize("terminal", [False, True])
async def test_every_terminal_write_stops_at_the_question(terminal: bool) -> None:
    examples = serious_examples()
    previews: list[dict[str, object]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST" and request.url.path == "/api/sure"
        assert request.headers["X-Hypergravity-Sure"] == "1"
        previews.append(json.loads(request.content))
        return httpx.Response(200, json={"required": True, "code": "once", "title": "Continue?", "facts": []})

    url = "http://example.invalid"
    async with httpx.AsyncClient(base_url=url, transport=httpx.MockTransport(respond)) as wire:
        mac = Mac(url, "test", client=wire)
        keys = AsyncMock(spec=Keyboard)
        keys.key.return_value = "n"
        keys.line.return_value = "no"
        if terminal:
            mac.review = Review(Screen(io.StringIO(), io.StringIO()), keys)
        for route, body in examples.items():
            method, path = route.split()
            keys.reset_mock()
            with pytest.raises(NotConfirmed) as exc:
                await mac.call(method, path, json=body)
            if terminal:
                assert exc.value.status == 1
                if body.get("bypass"):
                    keys.line.assert_awaited_once_with(or_empty=True)
                else:
                    keys.key.assert_awaited_once()
            elif body.get("bypass"):
                # Without a terminal, even preparing a Bypass grant is forbidden.
                assert not previews and exc.value.status == 3
                continue
            assert previews == [{"method": method, "path": path, "body": body}]
            previews.clear()
