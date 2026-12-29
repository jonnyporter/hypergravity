"""Keep a local live answer until it is clear which parts are words and which are calls."""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from typing import Any

from ..lmstudio import AccumulatedToolCall, StreamEvent, assemble_tool_calls
from ..localmodels.mlx_worker.speech.check import valid
from ..localmodels.mlx_worker.speech.stream import parameters
from ..localmodels.process import InvalidCall
from . import words
from .tools import COMPUTER_TOOLS, checked

_TOOL = r"\b(?:app_\w*|hand_over|list_apps|work_list)\b"
_CALL = re.compile(
    _TOOL + r'\s*(?:[({/]|\w+\s*=)|</?(?:atem:|tool|function|parameter)'
    r'|["\'](?:steps|then|thing|do|say|arguments|tool_calls?)["\']\s*:|\b(?:steps|then|thing|stakes)\s*=',
    re.I,
)
_UNSPOKEN = re.compile(_TOOL + r"|</?think>|" + _CALL.pattern, re.I)
_NAME = re.compile(r"(\w+)\b(.*)", re.S)
_ARGUMENT = re.compile(r"(\w+)\s*=\s*")


def _unique(items: list[tuple[str, Any]]) -> dict[str, Any]:
    values = dict(items)
    if len(values) != len(items):
        raise ValueError
    return values


def _read(text: str) -> tuple[str, dict[str, Any]]:
    """One whole JSON call, or a tool name followed by JSON arguments."""
    decoder = json.JSONDecoder(object_pairs_hook=_unique)
    # A model may print the same objects with single quotes. Never reinterpret escapes.
    if '"' not in text and "\\" not in text:
        text = text.replace("'", '"')
    if text.startswith("{"):
        call = decoder.decode(text)
        if set(call) != {"name", "arguments"}:
            raise ValueError
        return call["name"], call["arguments"]
    match = _NAME.fullmatch(text)
    if not match:
        raise ValueError
    name, tail = match[1], match[2].strip()
    if tail.startswith("(") and tail.endswith(")"):
        tail = tail[1:-1].strip()
        if not tail:
            return name, {}
    if tail.startswith("{"):
        return name, decoder.decode(tail)
    given: dict[str, Any] = {}
    while tail:
        if tail.startswith("/"):
            tail = tail[1:].lstrip()
        part = _ARGUMENT.match(tail)
        if not part or part[1] in given:
            raise ValueError
        given[part[1]], end = decoder.raw_decode(tail, part.end())
        tail = tail[end:]
        if tail and tail[0] not in "/, \r\n\t":
            raise ValueError
        tail = tail.lstrip()
        if tail.startswith(","):
            tail = tail[1:].lstrip()
            if not tail:
                raise ValueError
    if not given:
        raise ValueError
    return name, given


def _strict(schema: dict[str, Any]) -> dict[str, Any]:
    if "items" in schema:
        return dict(schema, items=_strict(schema["items"]))
    if "properties" in schema:
        return dict(schema, additionalProperties=False, properties={k: _strict(v) for k, v in schema["properties"].items()})
    return schema


def recover(text: str, schemas: dict[str, Any]) -> AccumulatedToolCall:
    """Never infer a target, discard a warning or recover part of a plan."""
    name, given = _read(text.strip())
    if not isinstance(name, str) or name not in schemas or name not in COMPUTER_TOOLS or not isinstance(given, dict):
        raise ValueError
    raw = json.dumps(given, allow_nan=False, ensure_ascii=False)
    raw.encode("utf-8")
    if not valid(raw, _strict(schemas[name])):
        raise ValueError
    for step in given.get("steps", [given]):
        tool = "app_" + step["do"] if name == "app_do" else name
        args = {k: v for k, v in step.items() if k != "do"}
        if "name" in args:
            if tool in ("app_look", "app_open") or "thing" in args or not args.pop("name").strip():
                raise ValueError
            # As in _planned, check a named step before its number is known.
            args["thing"] = "e1"
        if tool not in schemas or not valid(json.dumps(args), _strict(schemas[tool])):
            raise ValueError
        if "thing" in args and (not re.fullmatch(r"e[1-9]\d{0,6}", args["thing"]) or {"menu", "x", "y"} & args.keys()):
            raise ValueError
        if ("menu" in args and "option" in args or "times" in args and args["times"] not in (1, 2)
                or tool == "app_drag" and "to" in args and not re.fullmatch(r"e[1-9]\d{0,6}", args["to"])
                or "to" in args and {"to_x", "to_y"} & args.keys()
                or ("x" in args) != ("y" in args) or ("to_x" in args) != ("to_y" in args)):
            raise ValueError
    checked(name, given)
    return assemble_tool_calls([{"id": "", "name": name, "arguments": raw}], "stop")[0]


async def answer(
    ask: Callable[[bool], AsyncIterator[StreamEvent]], tools: list[dict[str, Any]], unconfirmed: str,
) -> AsyncIterator[StreamEvent]:
    """One retry before any call reaches the desk. A tool result never starts a retry here."""
    schemas = parameters(tools)
    for retry in (False, True):
        parts: list[str] = []
        calls: list[AccumulatedToolCall] = []
        reason, draft = None, False
        try:
            async with aclosing(ask(retry)) as events:  # type: ignore[type-var]
                async for event in events:
                    if event.kind == "content_delta":
                        parts.append(event.text)
                    elif event.kind == "tool_calls":
                        calls.extend(event.tool_calls)
                    elif event.kind == "done":
                        reason = event.finish_reason
                    elif event.kind == "tool_draft":
                        draft = True
                    else:
                        yield event
        except InvalidCall:
            reason = "refused"
        text = "".join(parts).strip()
        if reason == "stopped":
            yield StreamEvent(kind="done", finish_reason=reason)
            return
        if reason == "length" and not (text or calls or draft):
            # A thought filled the available room. There is no broken call to try again.
            yield StreamEvent(kind="content_delta", text=unconfirmed or words.NO_CALL)
            yield StreamEvent(kind="done", finish_reason=reason)
            return
        try:
            if reason not in ("stop", "tool_calls") or not calls and (draft or not text or reason == "tool_calls"):
                raise ValueError
            if calls and _CALL.search(text):
                raise ValueError
            if not calls and _UNSPOKEN.search(text):
                calls = [recover(text, schemas)]
                reason = "tool_calls"
            for call in calls:
                if call.name not in schemas or not valid(call.arguments_json, schemas[call.name]):
                    raise ValueError
                form = checked(call.name, json.loads(call.arguments_json))
                if "then" in form and _UNSPOKEN.search(form["then"]["say"]):
                    raise ValueError
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
            if not retry:
                continue
            text, calls, reason = words.NO_CALL, [], "stop"
        if calls:
            yield StreamEvent(kind="tool_calls", tool_calls=calls)
        else:
            yield StreamEvent(kind="content_delta", text=unconfirmed or text)
        yield StreamEvent(kind="done", finish_reason=reason)
        return
