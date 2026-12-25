"""Calls that are written with tags, or in a form of their own. Their arguments become JSON on the way."""

from __future__ import annotations

import html
import json
from dataclasses import dataclass

from .stream import (
    Gen,
    Stream,
    TextBuf,
    could_match,
    esc,
    extract_attrs,
    match_prefix,
    param_kind,
    parse_value,
    tail_len,
)

DSML = "\uff5cDSML\uff5c"


@dataclass(frozen=True)
class Tags:
    """How a family writes its calls with tags."""

    block_start: str
    block_end: str
    invoke_open: tuple[str, ...]
    invoke_end: str
    param_open: tuple[str, ...]
    param_end: str
    # Names stand in an attribute, not right after the tag.
    attr_tags: bool = True
    # A value has a line of its own.
    strip_nl: bool = False
    unescape: bool = False
    # An attribute says whether the value is a string.
    str_attr: bool = False
    key_end: str = ">"
    val_open: str = ""


def _opens(tag: str) -> tuple[str, ...]:
    return tuple(tag + space for space in " \t\n")


QWEN = Tags(
    "<tool_call>",
    "</tool_call>",
    ("<function=",),
    "</function>",
    ("<parameter=",),
    "</parameter>",
    attr_tags=False,
    strip_nl=True,
)
_GLM = Tags(
    "<tool_call>",
    "</tool_call>",
    (),
    "</tool_call>",
    ("<arg_key>",),
    "</arg_value>",
    attr_tags=False,
    key_end="</arg_key>",
    val_open="<arg_value>",
)
MUSE = Tags(
    "<atem:function_calls>",
    "</atem:function_calls>",
    _opens("<atem:invoke"),
    "</atem:invoke>",
    _opens("<atem:parameter"),
    "</atem:parameter>",
    unescape=True,
)
MINIMAX = Tags(
    "<minimax:tool_call>", "</minimax:tool_call>", _opens("<invoke"), "</invoke>", _opens("<parameter"), "</parameter>"
)
DEEPSEEK = Tags(
    f"<{DSML}tool_calls>",
    f"</{DSML}tool_calls>",
    _opens(f"<{DSML}invoke"),
    f"</{DSML}invoke>",
    _opens(f"<{DSML}parameter"),
    f"</{DSML}parameter>",
    str_attr=True,
)


def _stream_param(
    s: Stream,
    idx: int,
    key: str | None,
    kind: str,
    close_tag: str,
    followers: tuple[str, ...],
    strip_nl: bool,
    first: bool,
) -> Gen[None]:
    """Stream one raw-text parameter value (or Gemma string when key is None) with close-tag confirmation."""
    sep, chunks = ("" if first else ", "), []  # type: ignore[var-annotated]
    if kind == "string":
        s.emit_arg(idx, '"' if key is None else f'{sep}{json.dumps(key, ensure_ascii=False)}: "')

    def emit(raw: str) -> None:
        if raw:
            s.emit_arg(idx, esc(raw)) if kind == "string" else chunks.append(raw)

    def finish() -> None:
        s.emit_arg(
            idx,
            '"'
            if kind == "string"
            else f"{sep}{json.dumps(key, ensure_ascii=False)}: {json.dumps(parse_value(''.join(chunks), kind), ensure_ascii=False)}",
        )

    if strip_nl:
        while not s.buf:
            if not (yield from s.more()):
                if not s.cut:
                    finish()
                return
        if s.buf[0] == "\n":
            s.buf = s.buf[1:]
    while True:
        if (pos := s.buf.find(close_tag)) == -1:
            end = len(s.buf) - tail_len(s.buf, (close_tag,))
            end -= 1 if (strip_nl and end > 0 and s.buf[end - 1] == "\n") else 0
            if end > 0:
                emit(s.buf[:end])
                s.buf = s.buf[end:]
            if not (yield from s.more()):
                if s.buf and (kind == "string" or not s.cut):
                    emit(s.buf)
                    s.buf = ""
                if not s.cut:
                    finish()
                return
            continue
        before = s.buf[:pos]
        nl = strip_nl and before.endswith("\n")
        emit(before[:-1] if nl else before)
        held, s.buf, cws = ("\n" if nl else "") + close_tag, s.buf[pos + len(close_tag) :], ""
        while True:
            cws += yield from s.collect_ws()
            if not s.buf or match_prefix(s.buf, followers) is not None:
                if not (not s.buf and s.cut):
                    finish()
                return
            if could_match(s.buf, followers):
                if not (yield from s.more()):
                    if not s.cut:
                        finish()
                    return
                continue
            emit(held)
            s.buf = cws + s.buf
            break


def _stream_body(s: Stream, spec: Tags, name: str) -> Gen[None]:
    """Stream parameters and closing brace for one opened XML or GLM call."""
    idx, first = s.alloc_call(name), True
    s.emit_arg(idx, "{")
    end_marks = spec.param_open + (spec.invoke_end, spec.block_end)
    while True:
        if not (yield from s.skip_ws()) or (m := (yield from s.peek_any(end_marks))) is None:
            if not (s.eof and s.cut):
                s.emit_arg(idx, "}")
            return
        if m not in spec.param_open:
            if m == spec.invoke_end:
                s.buf = s.buf[len(m) :]
            s.emit_arg(idx, "}")
            return
        s.buf = s.buf[len(m) :]
        if (inner := (yield from s.read_until(spec.key_end))) is None:
            if not s.cut:
                s.emit_arg(idx, "}")
            return
        if spec.val_open:
            key = inner.strip()
            if not (yield from s.eat_opt(spec.val_open)):
                continue
            kind = param_kind(s.schemas, name, key)
        elif spec.attr_tags:
            attrs = extract_attrs(inner)
            rk = attrs.get("name", "")
            key = (html.unescape(rk) if spec.unescape else rk).strip()
            sa = attrs.get("string") if spec.str_attr else None
            kind = "string" if sa == "true" else "typed" if sa == "false" else param_kind(s.schemas, name, key)
        else:
            key = inner.strip()
            kind = param_kind(s.schemas, name, key)
        yield from _stream_param(
            s, idx, key, kind, spec.param_end, spec.param_open + (spec.invoke_end,), spec.strip_nl, first
        )
        first = False
        if s.eof:
            if not s.cut:
                s.emit_arg(idx, "}")
            return


def tag_call(s: Stream, origin: TextBuf, mark: str, spec: Tags) -> Gen[bool]:
    """Validate and stream an XML block (qwen, muse, minimax, deepseek)."""
    ws, first = (yield from s.collect_ws()), True
    while True:
        if not first and not (yield from s.skip_ws()):
            return True
        if (m := (yield from s.peek_any(spec.invoke_open if first else spec.invoke_open + (spec.block_end,)))) is None:
            return s.fail_mark(origin, mark, ws) if first else True
        if m == spec.block_end:
            s.buf = s.buf[len(m) :]
            return True
        while (gt := s.buf.find(">", len(m))) == -1:
            if not (yield from s.more()):
                return s.fail_mark(origin, mark, ws) if first else True
        inner = s.buf[len(m) : gt]
        rn = extract_attrs(inner).get("name", "") if spec.attr_tags else inner
        if not (name := (html.unescape(rn) if spec.unescape else rn).strip()):
            return s.fail_mark(origin, mark, ws) if first else True
        if first:
            origin.reset()
            first = False
        s.buf = s.buf[gt + 1 :]
        yield from _stream_body(s, spec, name)


def glm_call(s: Stream, origin: TextBuf, mark: str) -> Gen[bool]:
    """Validate and stream a GLM/Flint <tool_call>name...</tool_call>."""
    ws = yield from s.collect_ws()
    name = yield from s.read_while(lambda c: not c.isspace() and c not in "<>")
    ws2 = yield from s.collect_ws()
    if name and any(c.isalnum() for c in name) and (yield from s.peek_any(("<arg_key>", "</tool_call>"))):
        origin.reset()
        yield from _stream_body(s, _GLM, name)
        return True
    return s.fail_mark(origin, mark, ws + name + ws2)


def _gemma_key(s: Stream) -> Gen[str | None]:
    if (yield from s.peek_any(('<|"|>',))) is not None:
        s.buf = s.buf[5:]
        parts: list[str] = []
        while (part := (yield from s.read_until('<|"|>'))) is not None:
            parts.append(part)
            cws = yield from s.collect_ws()
            if not s.buf:
                return None
            if s.buf[0] == ":":
                s.buf = s.buf[1:]
                return "".join(parts)
            parts.append('<|"|>' + cws)
        return None
    raw, mark = yield from s.read_until_any((":", "}", "<tool_call|>"))
    if mark == ":":
        s.buf = s.buf[1:]
        return raw.strip()
    return None


def _gemma_val(s: Stream, idx: int, followers: tuple[str, ...], depth: int) -> Gen[None]:
    if not (yield from s.skip_ws()):
        if not s.cut:
            s.emit_arg(idx, "null")
        return
    if (yield from s.peek_any(('<|"|>',))) is not None:
        s.buf = s.buf[5:]
        yield from _stream_param(s, idx, None, "string", '<|"|>', followers, False, True)
        return
    if not s.buf:
        if not s.cut:
            s.emit_arg(idx, "null")
        return
    if s.buf[0] in "{[" and depth < 64:
        ch, s.buf = s.buf[0], s.buf[1:]
        yield from _gemma_seq(s, idx, "}" if ch == "{" else "]", depth + 1)
        return
    raw, mark = yield from s.read_until_any(followers + ("<tool_call|>",))
    if mark or not s.cut:
        t = raw.strip()
        s.emit_arg(idx, json.dumps(None if not t else parse_value(t, "typed"), ensure_ascii=False))


def _gemma_seq(s: Stream, idx: int, close_ch: str, depth: int = 0) -> Gen[None]:
    is_obj, first = (close_ch == "}"), True
    s.emit_arg(idx, "{" if is_obj else "[")
    while True:
        if (
            not (yield from s.skip_ws())
            or s.buf[0] == close_ch
            or (yield from s.peek_any(("<tool_call|>",))) is not None
        ):
            if s.buf.startswith(close_ch):
                s.buf = s.buf[1:]
            if not (s.eof and s.cut):
                s.emit_arg(idx, close_ch)
            return
        if is_obj and s.buf[0] == ",":
            s.buf = s.buf[1:]
            continue
        if is_obj:
            if (key := (yield from _gemma_key(s))) is None:
                if not s.cut:
                    s.emit_arg(idx, close_ch)
                return
            s.emit_arg(idx, f"{'' if first else ', '}{json.dumps(key, ensure_ascii=False)}: ")
        elif not first:
            s.emit_arg(idx, ", ")
        first = False
        yield from _gemma_val(s, idx, (",", close_ch), depth)
        if s.eof and s.cut:
            return
        if not (yield from s.skip_ws()) or s.buf[0] != ",":
            if s.buf.startswith(close_ch):
                s.buf = s.buf[1:]
            if not (s.eof and s.cut):
                s.emit_arg(idx, close_ch)
            return
        s.buf = s.buf[1:]


def gemma_call(s: Stream, origin: TextBuf, mark: str) -> Gen[bool]:
    """Validate and stream <|tool_call>call:name{...}<tool_call|>."""
    ws = yield from s.collect_ws()
    if (yield from s.peek_any(("call:",))) is None:
        return s.fail_mark(origin, mark, ws)
    s.buf = s.buf[5:]
    name = yield from s.read_while(lambda c: c.isalnum() or c in "_.:-")
    if name and s.buf.startswith("{"):
        s.buf = s.buf[1:]
        origin.reset()
        yield from _gemma_seq(s, s.alloc_call(name), "}")
        if not (s.eof and s.cut):
            yield from s.eat_opt("<tool_call|>")
        return True
    return s.fail_mark(origin, mark, ws + "call:" + name)
