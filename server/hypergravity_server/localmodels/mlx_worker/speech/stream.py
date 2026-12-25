"""What all formats share: the text as it comes in, and pieces of it going out as soon as they are sure."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Generator
from typing import Any, Literal, TypeVar

Event = (
    tuple[Literal["thought"], str]
    | tuple[Literal["text"], str]
    | tuple[Literal["call"], int, str]
    | tuple[Literal["arguments"], int, str]
)
_T = TypeVar("_T")
# Every reader is a generator: it yields when it needs more text, and returns what it has found.
Gen = Generator[None, None, _T]
_ATTR_RE = re.compile(r"""\b(\w+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""")

# How some models write these three.
_PYTHON = {"True": True, "False": False, "None": None}


def bad_const(_: str) -> Any:
    raise ValueError("non-finite")


def esc(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)[1:-1]


def match_prefix(text: str, targets: tuple[str, ...]) -> str | None:
    return next((t for t in targets if text.startswith(t)), None)


def could_match(text: str, targets: tuple[str, ...]) -> bool:
    return any(t.startswith(text) for t in targets)


def _build_schemas(tools: list[dict] | None) -> dict[str, dict[str, dict[str, Any]]]:
    """The parameters of each tool, by its name."""
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for tool in tools or ():
        if not isinstance(tool, dict):
            continue
        several = tool.get("tools") if tool.get("type") == "namespace" else None
        prefix = f"{tool['name']}." if isinstance(several, list) and tool.get("name") else ""
        for one in several if isinstance(several, list) else [tool]:
            fn = one.get("function", one) if isinstance(one, dict) else None
            if not isinstance(fn, dict) or not isinstance(fn.get("name"), str):
                continue
            properties = (fn.get("parameters") or {}).get("properties")
            if isinstance(properties, dict):
                out[prefix + fn["name"]] = properties
    return out


def _kind_of(value: Any) -> str:
    for kinds, name in (
        (bool, "boolean"),
        ((int, float), "number"),
        (str, "string"),
        (list, "array"),
        (dict, "object"),
    ):
        if isinstance(value, kinds):
            return name
    return "null"


def _schema_types(schema: dict[str, Any]) -> set[str]:
    """All types a value may have, also those that only its choices or alternatives name."""
    said = schema.get("type")
    types = {t.lower() for t in ([said] if isinstance(said, str) else said or ()) if isinstance(t, str)}
    types.update(_kind_of(value) for value in schema.get("enum") or ())
    for key in ("anyOf", "oneOf"):
        for choice in schema.get(key) or ():
            if isinstance(choice, dict):
                types |= _schema_types(choice)
    return types


def param_kind(schemas: dict[str, dict[str, dict[str, Any]]], fn: str, key: str) -> str:
    """ "string", "typed" for everything else, "unknown" when the tool does not say."""
    schema = (schemas.get(fn) or {}).get(key)
    types = _schema_types(schema) if isinstance(schema, dict) else set()
    if not types:
        return "unknown"
    texts = {"string", "str", "text"}
    return "string" if types & texts and types <= texts | {"null"} else "typed"


def parse_value(raw: str, kind: str) -> Any:
    text = raw.strip()
    if not text:
        return raw
    if kind == "typed" and text in _PYTHON:
        return _PYTHON[text]
    try:
        value = json.loads(text, parse_constant=bad_const)
    except ValueError:
        return raw
    return raw if kind == "unknown" and isinstance(value, str) else value


def _find_earliest(text: str, marks: tuple[str, ...]) -> tuple[int, str]:
    """Of two that begin at the same place, the longer one."""
    found = [(text.find(mark), -len(mark), mark) for mark in marks if mark in text]
    at, _, mark = min(found, default=(-1, 0, ""))
    return at, mark


def tail_len(text: str, marks: tuple[str, ...]) -> int:
    """How much of the end could be the beginning of a mark, and has to wait."""
    longest = max((len(mark) for mark in marks), default=0)
    for size in range(min(len(text), longest - 1), 0, -1):
        end = text[-size:]
        if any(len(mark) > size and mark.startswith(end) for mark in marks):
            return size
    return 0


def extract_attrs(inner: str) -> dict[str, str]:
    return {
        m[1]: next((value for value in m.group(2, 3, 4) if value is not None), "") for m in _ATTR_RE.finditer(inner)
    }


class TextBuf:
    """What goes out as thought or text, without the empty space at its beginning and end."""

    def __init__(self, kind: Literal["thought", "text"]) -> None:
        self.kind = kind
        self.started = False
        # Space that only counts when something follows.
        self.ws: list[str] = []

    def push(self, chunk: str) -> list[Event]:
        if not chunk or (not self.started and not (chunk := chunk.lstrip())):
            return []
        self.started = True
        if not (s := chunk.rstrip()):
            self.ws.append(chunk)
            return []
        out = "".join(self.ws) + s
        self.ws.clear()
        if len(s) < len(chunk):
            self.ws.append(chunk[len(s) :])
        return [(self.kind, out)]

    def reset(self) -> None:
        self.started = False
        self.ws.clear()


class Stream:
    """The text that has not been understood yet, and the events that came out of the rest."""

    def __init__(self, tools: list[dict] | None) -> None:
        self.schemas = _build_schemas(tools)
        self.buf = ""
        # No more text comes. If `cut`, the model was stopped in the middle of something.
        self.eof = self.cut = False
        self.next_idx = 0
        self.events: list[Event] = []
        self.thought, self.text = TextBuf("thought"), TextBuf("text")

    def more(self) -> Gen[bool]:
        if self.eof:
            return False
        prev = len(self.buf)
        yield
        return len(self.buf) > prev

    def alloc_call(self, name: str) -> int:
        idx = self.next_idx
        self.next_idx += 1
        self.events.append(("call", idx, name))
        return idx

    def emit_arg(self, idx: int, piece: str) -> None:
        if piece:
            self.events.append(("arguments", idx, piece))

    def push(self, target: TextBuf, chunk: str) -> None:
        if chunk:
            self.events.extend(target.push(chunk))

    def fail_mark(self, origin: TextBuf, mark: str, consumed: str = "") -> bool:
        """This was no call after all, only text that looked like one."""
        if not (self.eof and self.cut):
            self.push(origin, mark)
            self.buf = consumed + self.buf
        return False

    def collect_ws(self) -> Gen[str]:
        ws = ""
        while True:
            s = self.buf.lstrip()
            ws += self.buf[: len(self.buf) - len(s)]
            self.buf = s
            if s or not (yield from self.more()):
                return ws

    def skip_ws(self) -> Gen[bool]:
        yield from self.collect_ws()
        return bool(self.buf)

    def peek_any(self, targets: tuple[str, ...]) -> Gen[str | None]:
        while True:
            if (m := match_prefix(self.buf, targets)) is not None:
                return m
            if not could_match(self.buf, targets) or not (yield from self.more()):
                return None

    def eat_opt(self, mark: str) -> Gen[bool]:
        if (yield from self.skip_ws()) and (yield from self.peek_any((mark,))) is not None:
            self.buf = self.buf[len(mark) :]
            return True
        return False

    def read_until(self, mark: str) -> Gen[str | None]:
        while (pos := self.buf.find(mark)) == -1:
            if not (yield from self.more()):
                return None
        res, self.buf = self.buf[:pos], self.buf[pos + len(mark) :]
        return res

    def read_until_any(self, marks: tuple[str, ...]) -> Gen[tuple[str, str]]:
        """What stands before the first of these marks, and which one it was. The mark stays."""
        parts: list[str] = []
        while True:
            pos, mark = _find_earliest(self.buf, marks)
            if pos != -1:
                parts.append(self.buf[:pos])
                self.buf = self.buf[pos:]
                return "".join(parts), mark
            if safe := self.buf[: len(self.buf) - tail_len(self.buf, marks)]:
                parts.append(safe)
                self.buf = self.buf[len(safe) :]
            if not (yield from self.more()):
                parts.append(self.buf)
                self.buf = ""
                return "".join(parts), ""

    def read_while(self, pred: Callable[[str], bool]) -> Gen[str]:
        i = 0
        while True:
            while i < len(self.buf) and pred(self.buf[i]):
                i += 1
            if i < len(self.buf) or not (yield from self.more()):
                res, self.buf = self.buf[:i], self.buf[i:]
                return res

    def scan_to(self, marks: tuple[str, ...], target: TextBuf) -> Gen[str]:
        """Lets everything before the first of these marks out at once, and takes the mark away."""
        while True:
            pos, mark = _find_earliest(self.buf, marks)
            if pos != -1:
                if pos:
                    self.push(target, self.buf[:pos])
                self.buf = self.buf[pos + len(mark) :]
                return mark
            if safe := self.buf[: len(self.buf) - tail_len(self.buf, marks)]:
                self.push(target, safe)
                self.buf = self.buf[len(safe) :]
            if not (yield from self.more()):
                if self.buf:
                    self.push(target, self.buf)
                    self.buf = ""
                return ""
