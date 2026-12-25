"""Calls whose arguments are JSON. They go out as they come in."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

from .stream import Gen, Stream, TextBuf, bad_const

_NUMBER_AT_END = re.compile(r":\d+$")
_DEC = json.JSONDecoder(parse_constant=bad_const)


class RawJsonObj:
    """Watch braces outside JSON strings and emit raw JSON pieces verbatim."""

    def __init__(self) -> None:
        self.stack: list[str] = []
        self.in_str = self.esc = self.done = False
        self.last_tok = ""

    def feed(self, text: str) -> tuple[str, str]:
        if not text or self.done:
            return "", text
        if self.in_str and not self.esc and '"' not in text and "\\" not in text:
            return text, ""
        for i, ch in enumerate(text):
            if self.in_str:
                if self.esc:
                    self.esc = False
                elif ch == "\\":
                    self.esc = True
                elif ch == '"':
                    self.in_str, self.last_tok = False, '"'
            elif ch == '"':
                self.in_str = True
            elif ch in "{[":
                self.stack.append(ch)
                self.last_tok = ch
            elif ch in "}]":
                if self.stack:
                    self.stack.pop()
                self.last_tok = ch
                if not self.stack:
                    self.done = True
                    return text[: i + 1], text[i + 1 :]
            elif not ch.isspace():
                self.last_tok = ch
        return text, ""

    def close(self) -> str:
        out = (("\\" if self.esc else "") + '"') if self.in_str else ""
        if self.in_str:
            self.in_str, self.esc, self.last_tok = False, False, '"'
        out += ("null" if self.last_tok == ":" else "") + "".join(
            "}" if c == "{" else "]" for c in reversed(self.stack)
        )
        self.stack.clear()
        self.done = True
        return out

    def stream(self, s: Stream, idx: int) -> Gen[None]:
        while True:
            piece, s.buf = self.feed(s.buf)
            s.emit_arg(idx, piece)
            if self.done:
                return
            if not (yield from s.more()):
                if not s.cut:
                    s.emit_arg(idx, self.close())
                return


def _unpack_str_args(raw: str) -> str:
    """Arguments that came as a text with JSON in it. A broken end is closed."""
    text = raw.strip()
    if not text:
        return "{}"
    tries = [text]
    if text.startswith("{"):
        obj = RawJsonObj()
        piece, _ = obj.feed(text)
        tries.append(piece + ("" if obj.done else obj.close()))
    for one in tries:
        try:
            if isinstance(json.loads(one, parse_constant=bad_const), dict):
                return one
        except ValueError:
            pass
    return json.dumps({"raw": raw}, ensure_ascii=False)


def _try_decode(buf: str) -> tuple[str, Any, int]:
    ch = buf[0]
    if ch == '"':
        esc = False
        for c in buf[1:]:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                break
            elif ord(c) < 0x20:
                return "bad", None, 0
        else:
            return "wait", None, 0
    elif ch not in "-0123456789tfn":
        return "bad", None, 0
    elif not re.search(r"[,}\s]", buf):
        return "wait", None, 0
    try:
        val, end = _DEC.raw_decode(buf, 0)
        return "ok", val, end
    except ValueError:
        return "bad", None, 0


def _read_quoted(s: Stream, take: Callable[[int], str]) -> Gen[tuple[bool, list[str], bool]]:
    take(1)
    parts: list[str] = []
    esc = False
    while True:
        for i, c in enumerate(s.buf):
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                parts.append(take(i))
                take(1)
                return True, parts, False
        parts.append(take(len(s.buf)))
        if not (yield from s.more()):
            return False, parts, esc


def stream_json_envelope(s: Stream, origin: TextBuf | None, prefix: str, args_key: str) -> Gen[bool]:
    """Parse {"name": ..., "<args_key>": {...}} in any key order, streaming args."""
    raw: list[str] = []
    name: str | None = None
    saved: str | None = None
    idx, emitted, args_done, comma = -1, False, False, False

    def take(n: int) -> str:
        c = s.buf[:n]
        if not emitted:
            raw.append(c)
        s.buf = s.buf[n:]
        return c

    def ensure_call() -> int:
        nonlocal idx, emitted
        assert name is not None
        if not emitted:
            if origin is not None:
                origin.reset()
            idx, emitted = s.alloc_call(name), True
            raw.clear()
        return idx

    def rollback() -> bool:
        if emitted:
            return True
        if origin is not None and not (s.eof and s.cut):
            s.push(origin, prefix)
            s.buf = "".join(raw) + s.buf
        return False

    def finish() -> bool:
        if not s.cut and name is not None:
            if not args_done:
                s.emit_arg(ensure_call(), saved if saved is not None else "{}")
            return True
        return rollback()

    def ws_ok() -> Gen[bool]:
        ws = yield from s.collect_ws()
        if not emitted and ws:
            raw.append(ws)
        return bool(s.buf)

    def decode_next() -> Gen[tuple[str, Any]]:
        while True:
            st, val, end = _try_decode(s.buf)
            if st == "ok":
                take(end)
                return "ok", val
            if st == "bad" or not (yield from s.more()):
                return st, None

    if not s.buf.startswith("{"):
        return rollback()
    take(1)
    while True:
        if not (yield from ws_ok()):
            return finish()
        if s.buf[0] == "}":
            take(1)
            if name is None:
                return rollback()
            if not args_done:
                s.emit_arg(ensure_call(), saved if saved is not None else "{}")
            return True
        if comma:
            if s.buf[0] != ",":
                return rollback()
            take(1)
            comma = False
            continue
        if s.buf[0] != '"':
            return rollback()
        st, key = yield from decode_next()
        if st != "ok":
            return finish() if st == "wait" else rollback()
        if not (yield from ws_ok()) or s.buf[0] != ":":
            return rollback()
        take(1)
        if not (yield from ws_ok()):
            return finish()
        ch = s.buf[0]
        if key == args_key and not args_done and ch == "{" and name is not None:
            yield from RawJsonObj().stream(s, ensure_call())
            args_done = True
        elif key == args_key and not args_done and ch == '"':
            closed, parts, esc = yield from _read_quoted(s, take)
            if not closed and (s.cut or name is None):
                return rollback()
            try:
                unpacked = _unpack_str_args(json.loads('"' + "".join(parts) + ("\\" if esc else "") + '"'))
            except ValueError:
                unpacked = "{}"
            if name is not None and not args_done:
                s.emit_arg(ensure_call(), unpacked)
                args_done = True
            else:
                saved = unpacked
            if not closed:
                return True
        elif ch in "{[":
            obj, chunks, keep = RawJsonObj(), [], (key == args_key and not args_done and ch == "{")
            while True:
                piece, s.buf = obj.feed(s.buf)
                if keep:
                    chunks.append(piece)
                if not emitted:
                    raw.append(piece)
                if obj.done:
                    saved = "".join(chunks) if keep else saved
                    break
                if not (yield from s.more()):
                    return rollback() if keep else finish()
        else:
            st, val = yield from decode_next()
            if st != "ok":
                return finish() if st == "wait" else rollback()
            if key == "name":
                if not isinstance(val, str) or not val.strip():
                    return rollback()
                name = val.strip()
                if saved is not None and not args_done:
                    s.emit_arg(ensure_call(), saved)
                    args_done = True
        comma = True


def json_call(s: Stream, origin: TextBuf, mark: str) -> Gen[bool]:
    """Validate and stream <tool_call>{...}</tool_call>."""
    ws = yield from s.collect_ws()
    if not s.buf.startswith("{"):
        return s.fail_mark(origin, mark, ws)
    ok = yield from stream_json_envelope(s, origin, mark + ws, "arguments")
    if ok and not (s.eof and s.cut):
        yield from s.eat_opt("</tool_call>")
    return ok


def mistral_call(s: Stream, origin: TextBuf, mark: str) -> Gen[bool]:
    """Validate and stream [TOOL_CALLS]name[ARGS]{...} or [TOOL_CALLS][{...}]."""
    ws = yield from s.collect_ws()
    if not s.buf:
        return s.fail_mark(origin, mark, ws)
    if s.buf[0] == "[":
        s.buf = s.buf[1:]
        ws2 = yield from s.collect_ws()
        if not s.buf or s.buf[0] not in "{]":
            return s.fail_mark(origin, mark, ws + "[" + ws2)
        if s.buf[0] == "]":
            s.buf = s.buf[1:]
            origin.reset()
            return True
        if not (yield from stream_json_envelope(s, origin, mark + ws + "[" + ws2, "arguments")):
            return False
        while (yield from s.skip_ws()):
            if s.buf[0] == ",":
                s.buf = s.buf[1:]
            elif s.buf[0] == "]":
                s.buf = s.buf[1:]
                return True
            elif s.buf[0] != "{" or not (yield from stream_json_envelope(s, None, "", "arguments")):
                return True
        return True
    if s.buf[0] == "{":
        return (yield from stream_json_envelope(s, origin, mark + ws, "arguments"))
    name = yield from s.read_while(lambda c: c.isalnum() or c in "_.-")
    if not name or not any(c.isalnum() for c in name) or (yield from s.peek_any(("[ARGS]",))) is None:
        return s.fail_mark(origin, mark, ws + name)
    s.buf = s.buf[6:]
    ws2 = yield from s.collect_ws()
    if not s.buf.startswith("{"):
        return s.fail_mark(origin, mark, ws + name + "[ARGS]" + ws2)
    origin.reset()
    yield from RawJsonObj().stream(s, s.alloc_call(name))
    return True


def kimi_call(s: Stream, origin: TextBuf, mark: str) -> Gen[bool]:
    """Validate and stream a Kimi K2 tool call section."""
    cb, ca, ce, se = (
        "<|tool_call_begin|>",
        "<|tool_call_argument_begin|>",
        "<|tool_call_end|>",
        "<|tool_calls_section_end|>",
    )
    ws = yield from s.collect_ws()
    if (m := (yield from s.peek_any((cb, "functions.")))) is None:
        return s.fail_mark(origin, mark, ws)
    bare = m == "functions."
    if bare:
        ident = yield from s.read_while(lambda c: not c.isspace() and c != "<")
        if (yield from s.peek_any((ca,))) is None:
            return s.fail_mark(origin, mark, ws + ident)
        s.buf = ident + s.buf
    origin.reset()
    while True:
        if not bare:
            if not (yield from s.skip_ws()) or (tok := (yield from s.peek_any((cb, se)))) is None:
                return True
            s.buf = s.buf[len(tok) :]
            if tok == se:
                return True
        bare = False
        if (raw := (yield from s.read_until(ca))) is None:
            return True
        raw = raw.strip()
        name = _NUMBER_AT_END.sub("", raw[10:] if raw.startswith("functions.") else raw).strip()
        if not name:
            return True
        if not (yield from s.skip_ws()):
            if not s.cut:
                s.emit_arg(s.alloc_call(name), "{}")
            return True
        if s.buf[0] == "{":
            yield from RawJsonObj().stream(s, s.alloc_call(name))
        else:
            s.emit_arg(s.alloc_call(name), "{}")
        if not (s.eof and s.cut):
            yield from s.eat_opt(ce)
