"""Version 1 of a borrowed answer. Shared with the portable checker."""

from __future__ import annotations

import json
import math
import re
from typing import Any

PATH = "/ws/models/answer"
VERSION = 1


def borrowed(model_id: str) -> bool:
    return bool(re.fullmatch(r"far:[A-Za-z0-9_-]{43}:[A-Za-z0-9_-]{43}", model_id))


class WrongField(ValueError):
    """Only field names from this file, never a value from the peer."""


def require(ok: bool, field: str) -> None:
    if not ok:
        raise WrongField(field)


def string(obj: dict[str, Any], key: str, prefix: str = "") -> str:
    value = obj.get(key)
    require(isinstance(value, str) and bool(value.strip()), prefix + key)
    return value


def check_event(event: Any) -> str:
    require(isinstance(event, dict), "event")
    kind = string(event, "kind")
    if kind in ("content_delta", "reasoning_delta", "tool_draft"):
        require(isinstance(event.get("text"), str), "text")
        if kind == "tool_draft":
            require(isinstance(event.get("tool_name"), str), "tool_name")
    elif kind == "tool_calls":
        calls = event.get("tool_calls")
        require(isinstance(calls, list) and bool(calls), "tool_calls")
        ids = set()
        for n, call in enumerate(calls):
            prefix = f"tool_calls[{n}]"
            require(isinstance(call, dict), prefix)
            for key in ("id", "name", "arguments_json"):
                string(call, key, prefix + ".")
            require(call["id"] not in ids, prefix + ".id")
            ids.add(call["id"])
            try:
                args = json.loads(call["arguments_json"])
            except ValueError:
                raise WrongField(prefix + ".arguments_json") from None
            require(isinstance(args, dict), prefix + ".arguments_json")
    elif kind in ("loading", "reading", "speed"):
        figures = event.get("figures")
        require(isinstance(figures, dict), "figures")
        fields = {
            "loading": ("progress",),
            "reading": ("progress", "tokens", "total"),
            "speed": ("kept", "read", "read_seconds", "written", "write_seconds", "guessed"),
        }
        for key in fields[kind]:
            value = figures.get(key)
            require(type(value) in (int, float) and math.isfinite(value) and value >= 0, "figures." + key)
            if key == "progress":
                require(value <= 1, "figures.progress")
    elif kind == "done":
        require(event.get("finish_reason") in ("stop", "length", "tool_calls"), "finish_reason")
    elif kind == "error":
        string(event, "code")
    else:
        require(kind in ("waiting", "remembering"), "kind")
    return kind
