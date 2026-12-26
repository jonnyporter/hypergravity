"""Every write has a decision. Check the call sites and the transports that carry it."""

from __future__ import annotations

import ast
import json
import re
from collections import Counter
from pathlib import Path

import httpx
import pytest

from hypergravity_server.hyg.confirm import NotConfirmed
from hypergravity_server.hyg.mac import Mac
from hypergravity_server.sure.actions import CONDITIONAL, DECISIONS, REQUESTS, ROUTES, STEPS
from tests.contracts import ROOT, hyg, key, mounted, swift, swift_sites

METHODS = {"DELETE", "POST", "PATCH", "PUT"}
REVIEW = {key(*r.split()) for r in ROUTES.keys() | CONDITIONAL}
HYG = ROOT / "server/hypergravity_server/hyg"


def immediate() -> set[str]:
    result: set[str] = set()
    for line in Path(__file__).with_name("immediate_writes.txt").read_text().splitlines():
        if line and not line.startswith("#"):
            method, *paths = line.split()
            for path in paths:
                result.add(f"{method} /api/{path}")
    return result


def test_every_write_has_a_decision() -> None:
    writes = {route for route in mounted() if route.split()[0] in METHODS}
    assert writes - REVIEW == immediate()
    assert REVIEW <= writes
    source = (ROOT / "shared/Models/Sure.swift").read_text()
    patterns = re.findall(r'^\s*"([A-Z]+ /api/[^"]+)":', source, re.M)
    assert REVIEW == {p.replace("**", "{}") for p in patterns}
    for route, choices in [
        ("sessions/{}/do", STEPS), ("approvals/{}", DECISIONS), ("sessions/{}/request/{}", REQUESTS),
    ]:
        block = source.split('"POST /api/' + route + '":')[1].split("default:")[0]
        assert set(choices) == set(re.findall(r'case "(\w+)": return Choice', block))


def swift_review(source: str, line: int, method: str) -> bool:
    # Resolve the receiver at the actual method label, even if the path is built elsewhere.
    lines = source.splitlines(keepends=True)
    previous = "".join(lines[:line - 1])
    after = "".join(lines[line - 1:])
    labels = [m.start() for m in re.finditer(rf'\bmethod:\s*"{method}"', after) if m.start() < len(lines[line - 1])]
    allowed = r"\bawait\s+(?:(?:api|client|self)\.)?send(?:Status|Empty)?\(\s*$"
    return bool(labels) and all(re.search(allowed, previous + after[:index]) for index in labels)


def test_swift_calls_the_reviewing_client() -> None:
    queue = "shared/Speaking/DecisionQueue.swift"
    for route, sites in swift().items():
        if route not in REVIEW:
            continue
        for site in sites:
            name, number = site.split(":")
            source = (ROOT / name).read_text()
            line = int(number)
            if name == queue and "case let .sessionDo(" in source.splitlines()[line - 1]:
                # A voice destination. DecisionsModel performs the send below.
                assert route == "POST /api/sessions/{}/do"
                continue
            assert swift_review(source, line, route.split()[0]), (route, site)

    voice = (ROOT / "shared/Speaking/DecisionsModel.swift").read_text()
    assert "client.prepare(" in voice and "Sure.$approval.withValue" in voice
    assert "apiClient.submitApproval(" in (ROOT / "shared/Networking/SessionSocket.swift").read_text()
    for name in ["mac/Hypergravity/App/Main.swift", "ios/Hypergravity/App/HypergravityApp.swift"]:
        assert "SurePrompt.install()" in (ROOT / name).read_text()


def test_client_transport() -> None:
    net = ROOT / "shared/Networking"
    source = (net / "APIClient.swift").read_text()
    assert source.count("await sendRaw(") == 2
    assert "await sendStatus(" in (net / "PlacesCalls.swift").read_text()
    assert len(re.findall(r"await answer\(\s*method, path,", source)) == 2
    assert "await reviewed(" in source
    assert "Sure.draft(" in source and "try await present(question)" in source
    assert "Sure.replacement(" in source
    assert 'headers["X-Hypergravity-Sure"] = "1"' in source
    assert 'headers["X-Hypergravity-Code"] = confirmation' in source
    assert re.findall(r'await transfer\((\w+|"[A-Z]+")', source) == ['"GET"', 'method', 'method', '"POST"']
    assert 'transfer("POST", "/api/sure"' in source


def test_new_transport_needs_review() -> None:
    # Preview, widget and model traffic have no reason to send serious helper commands.
    direct = {
        "shared/Networking/APIClient.swift": 2,  # Reviewed requests and the project preview proxy.
        "shared/Networking/WidgetClient.swift": 1,  # Only pin and snooze.
        "mac/Hypergravity/Model/PreviewController.swift": 1,  # Reports preview state and proof.
        "shared/PhoneLocal/PhoneEndpointClient.swift": 1,  # A model provider, outside the helper.
    }
    found: dict[str, int] = {}
    for root in ("shared", "ios", "mac/Hypergravity"):
        for file in (ROOT / root).rglob("*.swift"):
            if "Tests" in file.parts or file.is_symlink():
                continue
            source = file.read_text()
            writes = re.findall(r'\.httpMethod\s*=\s*(?![=\s]|"GET"|"HEAD")', source)
            if writes:
                found[str(file.relative_to(ROOT))] = len(writes)
    assert found == direct
    widget = (ROOT / "shared/Networking/WidgetClient.swift").read_text()
    assert widget.count("X-Hypergravity-Sure") == 2
    assert [r for _, r in swift_sites(widget) if r.split()[0] in METHODS] == ["PATCH /api/sessions/{}"] * 2
    assert "PreviewAddress.isProxyTarget(target)" in (ROOT / "shared/Networking/APIClient.swift").read_text()
    assert "X-Hypergravity-Sure" in (ROOT / "mac/Hypergravity/Model/PreviewController.swift").read_text()


def test_unreviewed_swift_write_fails() -> None:
    for name in ["send", "sendStatus", "sendEmpty", "sendMacApp", "transport.send", "direct"]:
        sample = 'try await ' + name + '(method: "POST", path: "/api/sessions/one/land", timeout: 10)'
        [(line, _)] = swift_sites(sample)
        assert swift_review(sample, line, "POST") == (name in {"send", "sendStatus", "sendEmpty"})
    sample = 'try await send(method: "GET", path: "/api/guests")\nraw("POST", "/api/guests")'
    assert not swift_review(sample, 2, "POST")


def test_hyg_has_no_other_write_transport() -> None:
    calls = hyg()
    assert "POST /api/sure" in calls
    for route, sites in calls.items():
        if route not in REVIEW:
            continue
        for site in sites:
            name, number = site.split(":")
            line = (HYG / name).read_text().splitlines()[int(number) - 1]
            assert re.search(r"\b_?mac\.(post|patch|put|delete|call)\(|\b(?:_Target|Route|_reply)\(", line), (route, site)
    assert "self._mac.post(path, body)" in (HYG / "follow.py").read_text()
    assert ".mac.call(target.method, target.path" in (HYG / "decisions.py").read_text()
    assert ".mac.call(route.method, path" in (HYG / "more.py").read_text()
    direct: Counter[tuple[str, str]] = Counter()
    for path in HYG.glob("*.py"):
        direct.update((path.name, call) for call in direct_calls(path.read_text()))
    assert direct == {
        ("mac.py", "self._http.send"): 1,  # Read branch of Mac.call.
        ("confirm.py", "mac._http.send"): 1,  # Reviewed write.
        ("mcp.py", "client.stream"): 1,  # MCP bridge. It has its own approval requests.
        ("commands.py", "live.send"): 2,  # Session input and stop.
        ("follow.py", "live.send"): 1,
        ("follow.py", "self._live.send"): 2,
        ("terminal.py", "ws.send"): 1,  # Terminal frames.
    }


def direct_calls(source: str) -> list[str]:
    result = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        method = node.func.attr
        if method not in {"post", "put", "patch", "delete", "request", "send", "stream", "call"}:
            continue
        name = ast.unparse(node.func)
        if name in {"self.call", "out_queue.put"} or re.fullmatch(r"(.+\.)?_?mac\.(post|put|patch|delete|call)", name):
            continue
        if method == "stream" and node.args and ast.unparse(node.args[0]) == "'GET'":
            continue
        result.append(name)
    return result


def test_direct_hyg_write_fails() -> None:
    assert not direct_calls('desk.mac.post("/api/guests")')
    for call in ["httpx.post", "wire.request", "new_client.delete", "mac._http.send", "wire.stream"]:
        assert direct_calls(f'{call}("/api/guests")') == [call]


def concrete(route: str) -> str:
    path = re.sub(r"\{[^}]+}", "one", route.replace("{action}", "merge"))
    return path + "/item" if "{what:path}" in route else path


async def test_every_terminal_write_stops_at_the_question() -> None:
    examples = json.loads(Path(__file__).with_name("sure_writes.json").read_text())
    assert examples.keys() == {concrete(r) for r in ROUTES.keys() | CONDITIONAL}
    previews: list[dict[str, object]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST" and request.url.path == "/api/sure"
        assert request.headers["X-Hypergravity-Sure"] == "1"
        previews.append(json.loads(request.content))
        return httpx.Response(200, json={"required": True, "code": "once", "title": "Continue?", "facts": []})

    url = "http://example.invalid"
    async with httpx.AsyncClient(base_url=url, transport=httpx.MockTransport(respond)) as wire:
        mac = Mac(url, "test", client=wire)
        for route, body in examples.items():
            method, path = route.split()
            with pytest.raises(NotConfirmed):
                await mac.call(method, path, json=body)
            assert previews == [{"method": method, "path": path, "body": body}]
            previews.clear()
