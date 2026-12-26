"""An agent asks for a key. The person types it into a card, and the agent learns only that it is there."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import pytest
from office import git
from test_files import Mac, mac

__all__ = ["mac"]

KEY = "sk_live_MARKED0123456789"


def until(true: Callable[[], Any]) -> Any:
    end = time.monotonic() + 10
    while not (found := true()):
        assert time.monotonic() < end, "Waited in vain"
        time.sleep(0.02)
    return found


def asks(mac: Mac, name: str = "STRIPE_KEY") -> Any:  # noqa: F811
    portal, asked = mac.client.portal, mac.client.app.state.asked  # type: ignore[attr-defined]
    assert portal is not None
    return portal.start_task_soon(asked.ask, mac.session, name, "To send a bill", "Codex")


def waiting(mac: Mac) -> list[dict[str, Any]]:  # noqa: F811
    return mac.client.app.state.asked.waiting(mac.session)  # type: ignore[attr-defined]


def test_the_person_types_it_and_the_agent_never_sees_it(mac: Mac) -> None:  # noqa: F811
    (mac.repo / "billing.ts").write_text("// Bills\nconst key = process.env.STRIPE_KEY\n")
    git(mac.repo, "add", "-A")
    hears = asks(mac)
    [card] = until(lambda: waiting(mac))
    assert (card["name"], card["why"], card["who"], card["path"]) == ("STRIPE_KEY", "To send a bill", "Codex", ".env")
    assert card["seen_in"] == {"path": "billing.ts", "line": 2}
    answer = mac.client.post(f"/api/secrets/{card['id']}", json={"value": KEY})
    assert answer.status_code == 200 and KEY not in answer.text
    said = hears.result(10)
    assert said.startswith("It is in .env now") and KEY not in said and waiting(mac) == []
    assert f"STRIPE_KEY={KEY}" in (mac.repo / ".env").read_text().replace('"', "").replace("'", "")
    assert "KEY" not in git(mac.repo, "status", "--porcelain") and ".env" not in git(mac.repo, "status", "--porcelain")
    assert mac.client.post(f"/api/secrets/{card['id']}", json={"value": "again"}).status_code in (404, 409)
    assert KEY in (mac.repo / ".env").read_text()


def test_the_person_says_no(mac: Mac) -> None:  # noqa: F811
    hears = asks(mac)
    [card] = until(lambda: waiting(mac))
    assert card["seen_in"] is None  # Only what we have found ourselves is said.
    assert mac.client.post(f"/api/secrets/{card['id']}", json={"refused": True}).status_code == 200
    assert hears.result(10).startswith("The person said no") and not (mac.repo / ".env").exists()


@pytest.mark.parametrize("body", [{}, {"value": KEY, "refused": True}, {"value": ""}, {"value": [KEY]}])
def test_an_answer_that_is_none(mac: Mac, body: dict[str, Any]) -> None:  # noqa: F811
    hears = asks(mac)
    [card] = until(lambda: waiting(mac))
    answer = mac.client.post(f"/api/secrets/{card['id']}", json=body)
    assert answer.status_code == 422 and KEY not in answer.text and len(waiting(mac)) == 1
    mac.client.portal.call(mac.client.app.state.asked.stop, mac.session)  # type: ignore[attr-defined, union-attr]
    assert waiting(mac) == [] and hears.result(10).startswith("The person said no") is False


@pytest.mark.parametrize("name", [
    "PATH", "NODE_OPTIONS", "PYTHONPATH", "BASH_ENV", "GIT_SSH_COMMAND", "DYLD_INSERT_LIBRARIES", "a b", "", "X=1",
    "A\nB=2",
])  # fmt: skip
def test_some_names_cannot_be_asked_for(mac: Mac, name: str) -> None:  # noqa: F811
    assert "can’t be asked for" in asks(mac, name).result(10) and waiting(mac) == []


def test_nobody_floods_the_person_with_cards(mac: Mac) -> None:  # noqa: F811
    same = [asks(mac) for _ in range(3)]
    [card] = until(lambda: waiting(mac))
    mac.client.post(f"/api/secrets/{card['id']}", json={"value": KEY})
    assert all(one.result(10).startswith("It is in .env now") for one in same)
