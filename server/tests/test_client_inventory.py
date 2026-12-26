"""Protect the reader as call sites change spelling."""

import pytest

from tests.contracts import coming, hyg, mounted, report, swift, swift_sites


def test_client_routes(capsys: pytest.CaptureFixture[str]) -> None:
    assert not report(mounted(), swift(), hyg())
    capsys.readouterr()


def test_new_and_stale_exceptions_fail(capsys: pytest.CaptureFixture[str]) -> None:
    calls = {call: ["sample.swift:1"] for call in coming()}
    sample = "GET /api/future/{}"
    assert any(sample in error for error in report({}, calls | {sample: ["new"]}, {}))
    if calls:
        first = next(iter(calls))
        assert any(first in error for error in report({first: first}, calls, {}))
        del calls[first]
        assert any(first in error for error in report({}, calls, {}))
    capsys.readouterr()


def test_method_and_segment_are_significant() -> None:
    calls = swift_sites(r'''
        // send(method: "GET", path: "/api/old", timeout: 1)
        let path = try Self.safePathSegment(id, under: "/api/groups") + "/start"
        try await send(method: "DELETE", path: path, timeout: 10)
        try await send(method: "GET", path: "/api/groups/\(id)/start", timeout: 10)
        try await send(method: "POST",
                       path: "/api/groups/\(id)/start", timeout: 10)
    ''')
    routes = mounted()
    assert [k in routes for _, k in calls] == [False, False, True]
    with pytest.raises(AssertionError, match="Unresolved"):
        swift_sites('send(method: "POST", path: otherPath(id), timeout: 1)')


def test_indirect_clients() -> None:
    apps, terminal = swift(), hyg()
    assert {
        "GET /api/glance", "GET /api/files/raw", "DELETE /api/files/dropped/{}",
        "POST /api/tools/servers/{}/retry", "POST /api/project/checkpoints/{}/preview",
        "DELETE /api/sessions/{}/land", "WS /ws/events", "WS /ws/files", "WS /ws/sessions/{}",
        "POST /api/agents/mcp/requests/{}",
    } <= apps.keys()
    assert {
        "GET /api/decisions", "POST /api/questions/{}", "PUT /api/widgets/{}",
        "DELETE /api/sessions/{}/land", "POST /api/project/checkpoints/{}/restore",
        "WS /ws/sessions/{}",
    } <= terminal.keys()
