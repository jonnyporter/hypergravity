"""Field names in both directions, from producers and consumers, without opening a port."""

from __future__ import annotations

import ast
import inspect
import re
from collections import defaultdict
from unittest.mock import AsyncMock, Mock

import pytest

from hypergravity_server import groups, races
from hypergravity_server.main import dispatch_ws_client_event
from tests.contracts import ROOT

SERVER = ROOT / "server/hypergravity_server"
PROTOCOL = (ROOT / "shared/Models/ProtocolModels.swift").read_text()
FILES = (ROOT / "shared/Networking/FilesSocket.swift").read_text()
GLOBAL = (ROOT / "shared/Models/Workers.swift").read_text().split("enum GlobalEvent:")[1]


def _keys(source: str, block: str) -> set[str]:
    raw = dict(re.findall(r'case (\w+) = "(\w+)"', source))
    return {raw.get(k, k) for k in re.findall(r"forKey: \.(\w+)", block)} - {"type"}


def _properties(block: str) -> set[str]:
    return {k.strip() for row in re.findall(r"(?:var|let) ([\w, ]+):", block) for k in row.split(",")}


def _received(source: str) -> dict[str, set[str]]:
    result = {}
    for name, body in re.findall(r'case "(\w+)":(.*?)(?=\n        (?:case |default:))', source, re.S):
        result[name] = _keys(source, body)
        if "struct Box:" in body:
            result[name].update(_properties(body.split("}")[0]))
            continue
        for payload in re.findall(r"\b(\w+)\(from: decoder\)", body):
            struct = PROTOCOL.split(f"struct {payload}:")[1].split("\n}")[0]
            raw = dict(re.findall(r'case (\w+) = "(\w+)"', struct))
            result[name].update(raw.get(k, k) for k in _properties(struct))
    return result


def _sent() -> dict[str, set[str]]:
    result: dict[str, set[str]] = defaultdict(set)
    for path in SERVER.rglob("*.py"):
        if {"hyg", "places"}.intersection(path.relative_to(SERVER).parts) or path.name == "rules_runner.py" \
                or ("preview" in path.relative_to(SERVER).parts and path.name != "browser_tools.py"):
            continue
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.keyword) and node.arg == "figures" and isinstance(node.value, ast.Dict):
                fields = {k.value for k in node.value.keys if isinstance(k, ast.Constant)}
                if path.name in {"llama.py", "process.py"}:
                    result["model_speed" if path.name == "llama.py" else "model_reading"].update(fields)
            if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "_FIGURES" for t in node.targets
            ):
                result["model_speed"].update(ast.literal_eval(node.value))
            if not isinstance(node, ast.Dict):
                continue
            entries = {k.value: v for k, v in zip(node.keys, node.values) if isinstance(k, ast.Constant)}
            if any(k is None and isinstance(v, ast.Name) and v.id == "told" for k, v in zip(node.keys, node.values)):
                result["tool_draft"].update(entries)
            kind = entries.pop("type", None)
            if isinstance(kind, ast.Constant) and isinstance(kind.value, str):
                if kind.value in ("inputText", "inputImage") and path == SERVER / "agents/codex.py":
                    # The reply to a dynamic tool call goes only to the app server.
                    assert set(entries) == ({"text"} if kind.value == "inputText" else {"imageUrl"})
                    continue
                if kind.value == "control_response" and path == SERVER / "agents/claude_code.py":
                    # The PreToolUse answer goes only to the agent's stdin.
                    assert set(entries) == {"response"}
                    continue
                result[kind.value].update(entries)
            if isinstance(kind, ast.Constant) and kind.value == "session_purged":
                result[kind.value].update(re.findall(r'event\["(\w+)"\] = ', path.read_text()))
    return result


def test_event_fields() -> None:
    session = _received(PROTOCOL.split("enum ServerEvent:")[1])
    global_events = _received(GLOBAL)
    sent = _sent()
    for events in (session, global_events):
        assert events
        for name, fields in events.items():
            assert name in sent, name
            # Old helpers could include the tool ID on cancellations.
            optional = {"tool_call_id"} if name in {"approval_cancelled", "question_cancelled"} else set()
            assert sent[name] <= fields <= sent[name] | optional, (name, fields, sent[name])

    message = FILES.split("struct Message:")[1].split("}")[0]
    keys = _properties(message)
    files = set(re.findall(r'case "(\w+)":', FILES))
    # Agent protocols, schema types and ASGI envelopes never go to these sockets.
    other = set("array base64 boolean control_request exit function image image_url integer number object "
                "output ready string text tool_result tool_use url user wormhole_frame wormhole_hooks "
                "wormhole_welcome".split())
    emitted = {k for k in sent if k.split(".")[0] not in {"http", "websocket"}} - other
    received = session.keys() | global_events.keys() | files
    assert emitted == received
    assert {"path", "project", "session", "type"} <= keys
    for name in files:
        assert name in sent
        # "by" is a session ID. The views use the display name "who".
        assert sent[name] - {"by"} <= keys, name

    client = PROTOCOL.split("enum ClientEvent:")[1].split("\n}")[0]
    dispatch = inspect.getsource(dispatch_ws_client_event)
    accepts = {k: set(re.findall(r'payload.get\("(\w+)"', body)) for k, body in re.findall(
        r'if msg_type == "(\w+)":(.*?)(?=\n    (?:elif |else:))', dispatch, re.S
    )}
    outgoing = re.findall(r'c.encode\("(\w+)", forKey: .type\)(.*?)(?=\n        (?:case |}))', client, re.S)
    assert {k for k, _ in outgoing} == accepts.keys()
    for name, block in outgoing:
        assert _keys(client, block) == accepts[name], name
    watch = _properties(FILES.split("struct Watched:")[1].split("}")[0])
    api = (SERVER / "files/api.py").read_text()
    assert watch == set(re.findall(r'one.get\("(\w+)"', api))
    assert 'encode(["watch": files])' in FILES and 'payload.get("watch")' in api
    print("contract events", len(session) + len(global_events) + len(files) + len(outgoing) + 1)


def test_partial_updates_keep_the_fields_inside_the_event() -> None:
    workers = (ROOT / "shared/Models/Workers.swift").read_text()
    for name, payload in [("RaceComparison", races._event_payload), ("GroupSummary", groups._event_payload)]:
        source = workers.split(f"struct {name}:")[1].split("\n}")[0]
        decoder = source.split("\n    init(from decoder:")[1].split("\n    }")[0]
        keys = _keys(source, decoder) | set(re.findall(r"kindly\(\.(\w+)\)", decoder))
        aliases = dict(re.findall(r'case (\w+) = "(\w+)"', source))
        assert payload(Mock()).keys() <= {aliases.get(key, key) for key in keys}, name


@pytest.mark.asyncio
async def test_unknown_event_is_harmless() -> None:
    agent, send = Mock(), AsyncMock()
    for payload in [None, {"type": "future"}, {"type": "ping"}]:
        await dispatch_ws_client_event(session_id="s", payload=payload, agent=agent, send_json=send, rights="all")
    assert not agent.mock_calls
    assert [call.args[0]["type"] for call in send.await_args_list] == ["error", "pong"]
