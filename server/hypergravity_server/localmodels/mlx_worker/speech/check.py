"""Check the decoded calls too. Some models write them without a grammar."""

from __future__ import annotations

import json
import math
from typing import Any

from .stream import bad_const


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError("duplicate argument")
    return values


def _number(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("non-finite")
    return value


def valid(arguments: str, schema: dict[str, Any]) -> bool:
    try:
        given = json.loads(arguments, object_pairs_hook=_unique, parse_constant=bad_const, parse_float=_number)
        return isinstance(given, dict) and _fits(given, schema)
    except (ValueError, RecursionError):
        return False


def _fits(value: Any, schema: dict[str, Any] | bool) -> bool:
    if isinstance(schema, bool) or not schema:
        return schema is not False
    if "enum" in schema and not any(type(value) is type(item) and value == item for item in schema["enum"]):
        return False
    if "anyOf" in schema and not any(_fits(value, item) for item in schema["anyOf"]):
        return False
    if "oneOf" in schema and sum(_fits(value, item) for item in schema["oneOf"]) != 1:
        return False
    kind = schema.get("type")
    if kind:
        kinds = [kind] if isinstance(kind, str) else kind
        actual = {str: "string", int: "integer", float: "number", bool: "boolean", dict: "object", list: "array"}
        found = actual.get(type(value), "null")
        if found not in kinds and not (found == "integer" and "number" in kinds):
            return False
    if isinstance(value, dict):
        props, extra = schema.get("properties", {}), schema.get("additionalProperties", True)
        return all(key in value for key in schema.get("required", ())) and all(
            _fits(item, props.get(key, extra)) for key, item in value.items()
        )
    if isinstance(value, list):
        return all(_fits(item, schema.get("items", True)) for item in value)
    return True
