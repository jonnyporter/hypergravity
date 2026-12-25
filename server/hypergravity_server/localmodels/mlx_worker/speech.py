"""Stream splitter for model output: thinking, text, and tool calls as JSON."""

from __future__ import annotations

from collections.abc import Callable, Generator
from dataclasses import dataclass
import html
import json
import re
from typing import Any, Literal, TypeVar

Event = (
    tuple[Literal["thought"], str] | tuple[Literal["text"], str]
    | tuple[Literal["call"], int, str] | tuple[Literal["arguments"], int, str]
)
_T = TypeVar("_T")
Gen = Generator[None, None, _T]

_DSML = "\uff5cDSML\uff5c"
_STOPS = (
    "<|im_end|>", "<|eot|>", "<|eot_id|>", "<turn|>", "<|end_of_text|>",
    "<|endoftext|>", "<|content_model_end_sampling|>", "<\uff5cend\u2581of\u2581sentence\uff5c>",
)
_ATTR_RE = re.compile(r"""\b(\w+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""")
_TO_RE, _CHAN_RE, _KIMI_RE = re.compile(r"\bto=([^\s<|]+)"), re.compile(r"<\|channel\|>\s*([^\s<|]+)"), re.compile(r":\d+$")
_STYLE_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("muse", ("<atem:function_calls>",)), ("gemma", ("<|tool_call>",)), ("inkling", ("<|content_invoke_tool_json|>",)),
    ("deepseek", (f"<{_DSML}",)), ("minimax", ("<minimax:tool_call>",)), ("kimi", ("<|tool_calls_section_begin|>",)),
    ("harmony", ("<|channel|>commentary", "<|call|>")), ("mistral", ("[TOOL_CALLS]",)),
    ("glm", ("<arg_key>",)), ("qwen", ("<tool_call>", "<function=")), ("json", ("<tool_call>",)),
)

def _bad_const(_: str) -> Any: raise ValueError("non-finite")
_DEC = json.JSONDecoder(parse_constant=_bad_const)
def style_of(template: str) -> str:
    """The format that a chat template uses, from its marks. "plain" when there is none."""
    return next((n for n, ms in _STYLE_RULES if template and all(m in template for m in ms)), "plain")
def _esc(text: str) -> str: return json.dumps(text, ensure_ascii=False)[1:-1]
def _match_prefix(text: str, targets: tuple[str, ...]) -> str | None: return next((t for t in targets if text.startswith(t)), None)
def _could_match(text: str, targets: tuple[str, ...]) -> bool: return any(t.startswith(text) for t in targets)

def _build_schemas(tools: list[dict] | None) -> dict[str, dict[str, dict[str, Any]]]:
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for tool in tools or ():
        if not isinstance(tool, dict): continue
        is_ns = tool.get("type") == "namespace" and isinstance(tool.get("tools"), list)
        ns = f"{tool.get('name')}." if is_ns and tool.get("name") else ""
        for sub in (tool["tools"] if is_ns else [tool]):
            fn = sub.get("function", sub) if isinstance(sub, dict) else None
            if isinstance(fn, dict) and isinstance(fn.get("name"), str) and isinstance((p := (fn.get("parameters") or {}).get("properties")), dict):
                out[f"{ns}{fn['name']}"] = p
    return out

def _schema_types(schema: dict[str, Any]) -> set[str]:
    t, types = schema.get("type"), set()
    types.update([t.lower()] if isinstance(t, str) else [x.lower() for x in t if isinstance(x, str)] if isinstance(t, list) else [])
    for v in schema.get("enum") or ():
        types.add("null" if v is None else "boolean" if isinstance(v, bool) else "number" if isinstance(v, (int, float)) else "string" if isinstance(v, str) else "array" if isinstance(v, list) else "object" if isinstance(v, dict) else "")
    for k in ("anyOf", "oneOf"):
        for ch in schema.get(k) or ():
            if isinstance(ch, dict): types.update(_schema_types(ch))
    types.discard(""); return types

def _param_kind(schemas: dict[str, dict[str, dict[str, Any]]], fn: str, key: str) -> str:
    props = schemas.get(fn)
    if not props or not isinstance(props.get(key), dict) or not (types := _schema_types(props[key])): return "unknown"
    return "string" if (types & {"string", "str", "text"}) and types <= {"string", "str", "text", "null"} else "typed"

def _parse_value(raw: str, kind: str) -> Any:
    if not (s := raw.strip()): return raw
    if kind == "typed" and s in ("True", "False", "None"): return {"True": True, "False": False, "None": None}[s]
    try: val = json.loads(s, parse_constant=_bad_const)
    except ValueError: return raw
    return raw if (kind == "unknown" and isinstance(val, str)) else val

def _unpack_str_args(raw_str: str) -> str:
    if not (s := raw_str.strip()): return "{}"
    cands = [s]
    if s.startswith("{"):
        obj = _RawJsonObj(); p, _ = obj.feed(s); cands.append(p + ("" if obj.done else obj.close()))
    for c in cands:
        try:
            if isinstance(json.loads(c, parse_constant=_bad_const), dict): return c
        except ValueError: pass
    return json.dumps({"raw": raw_str}, ensure_ascii=False)

def _find_earliest(text: str, marks: tuple[str, ...]) -> tuple[int, str]:
    bp, bm = -1, ""
    for m in marks:
        if (pos := text.find(m)) != -1 and (bp == -1 or pos < bp or (pos == bp and len(m) > len(bm))): bp, bm = pos, m
    return bp, bm
def _tail_len(text: str, marks: tuple[str, ...]) -> int:
    if not text or not marks or (lim := min(len(text), max(len(m) for m in marks) - 1)) <= 0: return 0
    tail = text[-lim:]
    if not any(m[0] in tail for m in marks): return 0
    for sz in range(lim, 0, -1):
        suf = tail[-sz:]
        for m in marks:
            if len(m) > sz and m.startswith(suf): return sz
    return 0
def _think_state(opened: str, open_tag: str, close_tag: str) -> str:
    pos = opened.rfind(open_tag)
    return "thought" if (pos != -1 and opened.find(close_tag, pos + len(open_tag)) == -1) else ("text" if close_tag in opened else "start")
def _extract_attrs(inner: str) -> dict[str, str]:
    return {m.group(1): (m.group(2) if m.group(2) is not None else m.group(3) if m.group(3) is not None else m.group(4) or "") for m in _ATTR_RE.finditer(inner)}

class _TextBuf:
    """Emit thought or text pieces while dropping leading and trailing whitespace."""
    def __init__(self, kind: Literal["thought", "text"]) -> None:
        self.kind, self.started, self.ws = kind, False, []  # type: ignore[var-annotated]
    def push(self, chunk: str) -> list[Event]:
        if not chunk or (not self.started and not (chunk := chunk.lstrip())): return []
        self.started = True
        if not (s := chunk.rstrip()): self.ws.append(chunk); return []
        out = "".join(self.ws) + s; self.ws.clear()
        if len(s) < len(chunk): self.ws.append(chunk[len(s) :])
        return [(self.kind, out)]
    def reset(self) -> None: self.started = False; self.ws.clear()

class _Stream:
    """Shared input buffer, event sink, and streaming helpers."""
    def __init__(self, tools: list[dict] | None) -> None:
        self.schemas, self.buf, self.eof, self.cut, self.next_idx = _build_schemas(tools), "", False, False, 0
        self.events: list[Event] = []; self.thought, self.text = _TextBuf("thought"), _TextBuf("text")
    def more(self) -> Gen[bool]:
        if self.eof: return False
        prev = len(self.buf); yield; return len(self.buf) > prev
    def alloc_call(self, name: str) -> int:
        idx = self.next_idx; self.next_idx += 1; self.events.append(("call", idx, name)); return idx
    def emit_arg(self, idx: int, piece: str) -> None:
        if piece: self.events.append(("arguments", idx, piece))
    def push(self, target: _TextBuf, chunk: str) -> None:
        if chunk: self.events.extend(target.push(chunk))
    def fail_mark(self, origin: _TextBuf, mark: str, consumed: str = "") -> bool:
        if not (self.eof and self.cut): self.push(origin, mark); self.buf = consumed + self.buf
        return False
    def collect_ws(self) -> Gen[str]:
        ws = ""
        while True:
            s = self.buf.lstrip(); ws += self.buf[: len(self.buf) - len(s)]
            self.buf = s
            if s or not (yield from self.more()): return ws
    def skip_ws(self) -> Gen[bool]: yield from self.collect_ws(); return bool(self.buf)
    def peek_any(self, targets: tuple[str, ...]) -> Gen[str | None]:
        while True:
            if (m := _match_prefix(self.buf, targets)) is not None: return m
            if not _could_match(self.buf, targets) or not (yield from self.more()): return None
    def eat_opt(self, mark: str) -> Gen[bool]:
        if (yield from self.skip_ws()) and (yield from self.peek_any((mark,))) is not None:
            self.buf = self.buf[len(mark) :]; return True
        return False
    def read_until(self, mark: str) -> Gen[str | None]:
        while (pos := self.buf.find(mark)) == -1:
            if not (yield from self.more()): return None
        res, self.buf = self.buf[:pos], self.buf[pos + len(mark) :]; return res
    def read_until_any(self, marks: tuple[str, ...]) -> Gen[tuple[str, str]]:
        parts: list[str] = []
        while True:
            pos, mark = _find_earliest(self.buf, marks)
            if pos != -1: parts.append(self.buf[:pos]); self.buf = self.buf[pos:]; return "".join(parts), mark
            if safe := self.buf[: len(self.buf) - _tail_len(self.buf, marks)]:
                parts.append(safe); self.buf = self.buf[len(safe) :]
            if not (yield from self.more()): parts.append(self.buf); self.buf = ""; return "".join(parts), ""
    def read_while(self, pred: Callable[[str], bool]) -> Gen[str]:
        i = 0
        while True:
            while i < len(self.buf) and pred(self.buf[i]): i += 1
            if i < len(self.buf) or not (yield from self.more()):
                res, self.buf = self.buf[:i], self.buf[i:]; return res
    def scan_to(self, marks: tuple[str, ...], target: _TextBuf) -> Gen[str]:
        while True:
            pos, mark = _find_earliest(self.buf, marks)
            if pos != -1:
                if pos: self.push(target, self.buf[:pos])
                self.buf = self.buf[pos + len(mark) :]; return mark
            if safe := self.buf[: len(self.buf) - _tail_len(self.buf, marks)]:
                self.push(target, safe); self.buf = self.buf[len(safe) :]
            if not (yield from self.more()):
                if self.buf: self.push(target, self.buf); self.buf = ""
                return ""

class _RawJsonObj:
    """Watch braces outside JSON strings and emit raw JSON pieces verbatim."""
    def __init__(self) -> None:
        self.stack: list[str] = []; self.in_str = self.esc = self.done = False; self.last_tok = ""
    def feed(self, text: str) -> tuple[str, str]:
        if not text or self.done: return "", text
        if self.in_str and not self.esc and '"' not in text and "\\" not in text: return text, ""
        for i, ch in enumerate(text):
            if self.in_str:
                if self.esc: self.esc = False
                elif ch == "\\": self.esc = True
                elif ch == '"': self.in_str, self.last_tok = False, '"'
            elif ch == '"': self.in_str = True
            elif ch in "{[": self.stack.append(ch); self.last_tok = ch
            elif ch in "}]":
                if self.stack: self.stack.pop()
                self.last_tok = ch
                if not self.stack: self.done = True; return text[: i + 1], text[i + 1 :]
            elif not ch.isspace(): self.last_tok = ch
        return text, ""
    def close(self) -> str:
        out = (("\\" if self.esc else "") + '"') if self.in_str else ""
        if self.in_str: self.in_str, self.esc, self.last_tok = False, False, '"'
        out += ("null" if self.last_tok == ":" else "") + "".join("}" if c == "{" else "]" for c in reversed(self.stack))
        self.stack.clear(); self.done = True; return out
    def stream(self, s: _Stream, idx: int) -> Gen[None]:
        while True:
            piece, s.buf = self.feed(s.buf); s.emit_arg(idx, piece)
            if self.done: return
            if not (yield from s.more()):
                if not s.cut: s.emit_arg(idx, self.close())
                return

def _try_decode(buf: str) -> tuple[str, Any, int]:
    ch = buf[0]
    if ch == '"':
        esc = False
        for c in buf[1:]:
            if esc: esc = False
            elif c == "\\": esc = True
            elif c == '"': break
            elif ord(c) < 0x20: return "bad", None, 0
        else: return "wait", None, 0
    elif ch not in "-0123456789tfn": return "bad", None, 0
    elif not re.search(r"[,}\s]", buf): return "wait", None, 0
    try: val, end = _DEC.raw_decode(buf, 0); return "ok", val, end
    except ValueError: return "bad", None, 0

def _read_quoted(s: _Stream, take: Callable[[int], str]) -> Gen[tuple[bool, list[str], bool]]:
    take(1); parts: list[str] = []; esc = False
    while True:
        for i, c in enumerate(s.buf):
            if esc: esc = False
            elif c == "\\": esc = True
            elif c == '"': parts.append(take(i)); take(1); return True, parts, False
        parts.append(take(len(s.buf)))
        if not (yield from s.more()): return False, parts, esc

def _stream_json_envelope(s: _Stream, origin: _TextBuf | None, prefix: str, args_key: str) -> Gen[bool]:
    """Parse {"name": ..., "<args_key>": {...}} in any key order, streaming args."""
    raw: list[str] = []; name: str | None = None; saved: str | None = None
    idx, emitted, args_done, comma = -1, False, False, False

    def take(n: int) -> str:
        c = s.buf[:n]
        if not emitted: raw.append(c)
        s.buf = s.buf[n:]; return c
    def ensure_call() -> int:
        nonlocal idx, emitted
        assert name is not None
        if not emitted:
            if origin is not None: origin.reset()
            idx, emitted = s.alloc_call(name), True; raw.clear()
        return idx
    def rollback() -> bool:
        if emitted: return True
        if origin is not None and not (s.eof and s.cut): s.push(origin, prefix); s.buf = "".join(raw) + s.buf
        return False
    def finish() -> bool:
        if not s.cut and name is not None:
            if not args_done: s.emit_arg(ensure_call(), saved if saved is not None else "{}")
            return True
        return rollback()
    def ws_ok() -> Gen[bool]:
        ws = yield from s.collect_ws()
        if not emitted and ws: raw.append(ws)
        return bool(s.buf)
    def decode_next() -> Gen[tuple[str, Any]]:
        while True:
            st, val, end = _try_decode(s.buf)
            if st == "ok": take(end); return "ok", val
            if st == "bad" or not (yield from s.more()): return st, None
    if not s.buf.startswith("{"): return rollback()
    take(1)
    while True:
        if not (yield from ws_ok()): return finish()
        if s.buf[0] == "}":
            take(1)
            if name is None: return rollback()
            if not args_done: s.emit_arg(ensure_call(), saved if saved is not None else "{}")
            return True
        if comma:
            if s.buf[0] != ",": return rollback()
            take(1); comma = False; continue
        if s.buf[0] != '"': return rollback()
        st, key = yield from decode_next()
        if st != "ok": return finish() if st == "wait" else rollback()
        if not (yield from ws_ok()) or s.buf[0] != ":": return rollback()
        take(1)
        if not (yield from ws_ok()): return finish()
        ch = s.buf[0]
        if key == args_key and not args_done and ch == "{" and name is not None:
            yield from _RawJsonObj().stream(s, ensure_call()); args_done = True
        elif key == args_key and not args_done and ch == '"':
            closed, parts, esc = yield from _read_quoted(s, take)
            if not closed and (s.cut or name is None): return rollback()
            try: unpacked = _unpack_str_args(json.loads('"' + "".join(parts) + ("\\" if esc else "") + '"'))
            except ValueError: unpacked = "{}"
            if name is not None and not args_done: s.emit_arg(ensure_call(), unpacked); args_done = True
            else: saved = unpacked
            if not closed: return True
        elif ch in "{[":
            obj, chunks, keep = _RawJsonObj(), [], (key == args_key and not args_done and ch == "{")
            while True:
                piece, s.buf = obj.feed(s.buf)
                if keep: chunks.append(piece)
                if not emitted: raw.append(piece)
                if obj.done: saved = "".join(chunks) if keep else saved; break
                if not (yield from s.more()): return rollback() if keep else finish()
        else:
            st, val = yield from decode_next()
            if st != "ok": return finish() if st == "wait" else rollback()
            if key == "name":
                if not isinstance(val, str) or not val.strip(): return rollback()
                name = val.strip()
                if saved is not None and not args_done: s.emit_arg(ensure_call(), saved); args_done = True
        comma = True

@dataclass(frozen=True)
class _XmlSpec:
    block_start: str; block_end: str; invoke_open: tuple[str, ...]; invoke_end: str
    param_open: tuple[str, ...]; param_end: str; attr_tags: bool = True
    strip_nl: bool = False; unescape: bool = False; str_attr: bool = False
    key_end: str = ">"; val_open: str = ""

_QWEN_SPEC = _XmlSpec("<tool_call>", "</tool_call>", ("<function=",), "</function>", ("<parameter=",), "</parameter>", False, True)
_GLM_SPEC = _XmlSpec("<tool_call>", "</tool_call>", (), "</tool_call>", ("<arg_key>",), "</arg_value>", False, False, key_end="</arg_key>", val_open="<arg_value>")
_MUSE_SPEC = _XmlSpec("<atem:function_calls>", "</atem:function_calls>", ("<atem:invoke ", "<atem:invoke\t", "<atem:invoke\n"), "</atem:invoke>", ("<atem:parameter ", "<atem:parameter\t", "<atem:parameter\n"), "</atem:parameter>", unescape=True)
_MINIMAX_SPEC = _XmlSpec("<minimax:tool_call>", "</minimax:tool_call>", ("<invoke ", "<invoke\t", "<invoke\n"), "</invoke>", ("<parameter ", "<parameter\t", "<parameter\n"), "</parameter>")
_DEEPSEEK_SPEC = _XmlSpec(f"<{_DSML}tool_calls>", f"</{_DSML}tool_calls>", (f"<{_DSML}invoke ", f"<{_DSML}invoke\t", f"<{_DSML}invoke\n"), f"</{_DSML}invoke>", (f"<{_DSML}parameter ", f"<{_DSML}parameter\t", f"<{_DSML}parameter\n"), f"</{_DSML}parameter>", str_attr=True)

def _stream_param(s: _Stream, idx: int, key: str | None, kind: str, close_tag: str, followers: tuple[str, ...], strip_nl: bool, first: bool) -> Gen[None]:
    """Stream one raw-text parameter value (or Gemma string when key is None) with close-tag confirmation."""
    sep, chunks = ("" if first else ", "), []  # type: ignore[var-annotated]
    if kind == "string": s.emit_arg(idx, '"' if key is None else f'{sep}{json.dumps(key, ensure_ascii=False)}: "')
    def emit(raw: str) -> None:
        if raw: s.emit_arg(idx, _esc(raw)) if kind == "string" else chunks.append(raw)
    def finish() -> None:
        s.emit_arg(idx, '"' if kind == "string" else f"{sep}{json.dumps(key, ensure_ascii=False)}: {json.dumps(_parse_value(''.join(chunks), kind), ensure_ascii=False)}")
    if strip_nl:
        while not s.buf:
            if not (yield from s.more()):
                if not s.cut: finish()
                return
        if s.buf[0] == "\n": s.buf = s.buf[1:]
    while True:
        if (pos := s.buf.find(close_tag)) == -1:
            end = len(s.buf) - _tail_len(s.buf, (close_tag,))
            end -= 1 if (strip_nl and end > 0 and s.buf[end - 1] == "\n") else 0
            if end > 0: emit(s.buf[:end]); s.buf = s.buf[end:]
            if not (yield from s.more()):
                if s.buf and (kind == "string" or not s.cut): emit(s.buf); s.buf = ""
                if not s.cut: finish()
                return
            continue
        before = s.buf[:pos]; nl = strip_nl and before.endswith("\n"); emit(before[:-1] if nl else before)
        held, s.buf, cws = ("\n" if nl else "") + close_tag, s.buf[pos + len(close_tag) :], ""
        while True:
            cws += yield from s.collect_ws()
            if not s.buf or _match_prefix(s.buf, followers) is not None:
                if not (not s.buf and s.cut): finish()
                return
            if _could_match(s.buf, followers):
                if not (yield from s.more()):
                    if not s.cut: finish()
                    return
                continue
            emit(held); s.buf = cws + s.buf; break

def _stream_xml_body(s: _Stream, spec: _XmlSpec, name: str) -> Gen[None]:
    """Stream parameters and closing brace for one opened XML or GLM call."""
    idx, first = s.alloc_call(name), True; s.emit_arg(idx, "{")
    end_marks = spec.param_open + (spec.invoke_end, spec.block_end)
    while True:
        if not (yield from s.skip_ws()) or (m := (yield from s.peek_any(end_marks))) is None:
            if not (s.eof and s.cut): s.emit_arg(idx, "}")
            return
        if m not in spec.param_open:
            if m == spec.invoke_end: s.buf = s.buf[len(m) :]
            s.emit_arg(idx, "}"); return
        s.buf = s.buf[len(m) :]
        if (inner := (yield from s.read_until(spec.key_end))) is None:
            if not s.cut: s.emit_arg(idx, "}")
            return
        if spec.val_open:
            key = inner.strip()
            if not (yield from s.eat_opt(spec.val_open)): continue
            kind = _param_kind(s.schemas, name, key)
        elif spec.attr_tags:
            attrs = _extract_attrs(inner); rk = attrs.get("name", "")
            key = (html.unescape(rk) if spec.unescape else rk).strip()
            sa = attrs.get("string") if spec.str_attr else None
            kind = "string" if sa == "true" else "typed" if sa == "false" else _param_kind(s.schemas, name, key)
        else:
            key = inner.strip(); kind = _param_kind(s.schemas, name, key)
        yield from _stream_param(s, idx, key, kind, spec.param_end, spec.param_open + (spec.invoke_end,), spec.strip_nl, first)
        first = False
        if s.eof:
            if not s.cut: s.emit_arg(idx, "}")
            return

def _xml_call(s: _Stream, spec: _XmlSpec, origin: _TextBuf, mark: str) -> Gen[bool]:
    """Validate and stream an XML block (qwen, muse, minimax, deepseek)."""
    ws, first = (yield from s.collect_ws()), True
    while True:
        if not first and not (yield from s.skip_ws()): return True
        if (m := (yield from s.peek_any(spec.invoke_open if first else spec.invoke_open + (spec.block_end,)))) is None:
            return s.fail_mark(origin, mark, ws) if first else True
        if m == spec.block_end: s.buf = s.buf[len(m) :]; return True
        while (gt := s.buf.find(">", len(m))) == -1:
            if not (yield from s.more()): return s.fail_mark(origin, mark, ws) if first else True
        inner = s.buf[len(m) : gt]; rn = _extract_attrs(inner).get("name", "") if spec.attr_tags else inner
        if not (name := (html.unescape(rn) if spec.unescape else rn).strip()):
            return s.fail_mark(origin, mark, ws) if first else True
        if first: origin.reset(); first = False
        s.buf = s.buf[gt + 1 :]; yield from _stream_xml_body(s, spec, name)

def _glm_call(s: _Stream, origin: _TextBuf, mark: str) -> Gen[bool]:
    """Validate and stream a GLM/Flint <tool_call>name...</tool_call>."""
    ws = yield from s.collect_ws()
    name = yield from s.read_while(lambda c: not c.isspace() and c not in "<>")
    ws2 = yield from s.collect_ws()
    if name and any(c.isalnum() for c in name) and (yield from s.peek_any(("<arg_key>", "</tool_call>"))):
        origin.reset(); yield from _stream_xml_body(s, _GLM_SPEC, name); return True
    return s.fail_mark(origin, mark, ws + name + ws2)

def _gemma_key(s: _Stream) -> Gen[str | None]:
    if (yield from s.peek_any(('<|"|>',))) is not None:
        s.buf = s.buf[5:]; parts: list[str] = []
        while (part := (yield from s.read_until('<|"|>'))) is not None:
            parts.append(part); cws = yield from s.collect_ws()
            if not s.buf: return None
            if s.buf[0] == ":": s.buf = s.buf[1:]; return "".join(parts)
            parts.append('<|"|>' + cws)
        return None
    raw, mark = yield from s.read_until_any((":", "}", "<tool_call|>"))
    if mark == ":": s.buf = s.buf[1:]; return raw.strip()
    return None

def _gemma_val(s: _Stream, idx: int, followers: tuple[str, ...], depth: int) -> Gen[None]:
    if not (yield from s.skip_ws()):
        if not s.cut: s.emit_arg(idx, "null")
        return
    if (yield from s.peek_any(('<|"|>',))) is not None:
        s.buf = s.buf[5:]; yield from _stream_param(s, idx, None, "string", '<|"|>', followers, False, True); return
    if not s.buf:
        if not s.cut: s.emit_arg(idx, "null")
        return
    if s.buf[0] in "{[" and depth < 64:
        ch, s.buf = s.buf[0], s.buf[1:]
        yield from _gemma_seq(s, idx, "}" if ch == "{" else "]", depth + 1); return
    raw, mark = yield from s.read_until_any(followers + ("<tool_call|>",))
    if mark or not s.cut:
        t = raw.strip(); s.emit_arg(idx, json.dumps(None if not t else _parse_value(t, "typed"), ensure_ascii=False))

def _gemma_seq(s: _Stream, idx: int, close_ch: str, depth: int = 0) -> Gen[None]:
    is_obj, first = (close_ch == "}"), True; s.emit_arg(idx, "{" if is_obj else "[")
    while True:
        if not (yield from s.skip_ws()) or s.buf[0] == close_ch or (yield from s.peek_any(("<tool_call|>",))) is not None:
            if s.buf.startswith(close_ch): s.buf = s.buf[1:]
            if not (s.eof and s.cut): s.emit_arg(idx, close_ch)
            return
        if is_obj and s.buf[0] == ",": s.buf = s.buf[1:]; continue
        if is_obj:
            if (key := (yield from _gemma_key(s))) is None:
                if not s.cut: s.emit_arg(idx, close_ch)
                return
            s.emit_arg(idx, f'{"" if first else ", "}{json.dumps(key, ensure_ascii=False)}: ')
        elif not first: s.emit_arg(idx, ", ")
        first = False; yield from _gemma_val(s, idx, (",", close_ch), depth)
        if s.eof and s.cut: return
        if not (yield from s.skip_ws()) or s.buf[0] != ",":
            if s.buf.startswith(close_ch): s.buf = s.buf[1:]
            if not (s.eof and s.cut): s.emit_arg(idx, close_ch)
            return
        s.buf = s.buf[1:]

def _gemma_call(s: _Stream, origin: _TextBuf, mark: str) -> Gen[bool]:
    """Validate and stream <|tool_call>call:name{...}<tool_call|>."""
    ws = yield from s.collect_ws()
    if (yield from s.peek_any(("call:",))) is None: return s.fail_mark(origin, mark, ws)
    s.buf = s.buf[5:]; name = yield from s.read_while(lambda c: c.isalnum() or c in "_.:-")
    if name and s.buf.startswith("{"):
        s.buf = s.buf[1:]; origin.reset(); yield from _gemma_seq(s, s.alloc_call(name), "}")
        if not (s.eof and s.cut): yield from s.eat_opt("<tool_call|>")
        return True
    return s.fail_mark(origin, mark, ws + "call:" + name)

def _json_call(s: _Stream, origin: _TextBuf, mark: str) -> Gen[bool]:
    """Validate and stream <tool_call>{...}</tool_call>."""
    ws = yield from s.collect_ws()
    if not s.buf.startswith("{"): return s.fail_mark(origin, mark, ws)
    ok = yield from _stream_json_envelope(s, origin, mark + ws, "arguments")
    if ok and not (s.eof and s.cut): yield from s.eat_opt("</tool_call>")
    return ok

def _mistral_call(s: _Stream, origin: _TextBuf, mark: str) -> Gen[bool]:
    """Validate and stream [TOOL_CALLS]name[ARGS]{...} or [TOOL_CALLS][{...}]."""
    ws = yield from s.collect_ws()
    if not s.buf: return s.fail_mark(origin, mark, ws)
    if s.buf[0] == "[":
        s.buf = s.buf[1:]; ws2 = yield from s.collect_ws()
        if not s.buf or s.buf[0] not in "{]": return s.fail_mark(origin, mark, ws + "[" + ws2)
        if s.buf[0] == "]": s.buf = s.buf[1:]; origin.reset(); return True
        if not (yield from _stream_json_envelope(s, origin, mark + ws + "[" + ws2, "arguments")): return False
        while (yield from s.skip_ws()):
            if s.buf[0] == ",": s.buf = s.buf[1:]
            elif s.buf[0] == "]": s.buf = s.buf[1:]; return True
            elif s.buf[0] != "{" or not (yield from _stream_json_envelope(s, None, "", "arguments")): return True
        return True
    if s.buf[0] == "{": return (yield from _stream_json_envelope(s, origin, mark + ws, "arguments"))
    name = yield from s.read_while(lambda c: c.isalnum() or c in "_.-")
    if not name or not any(c.isalnum() for c in name) or (yield from s.peek_any(("[ARGS]",))) is None:
        return s.fail_mark(origin, mark, ws + name)
    s.buf = s.buf[6:]; ws2 = yield from s.collect_ws()
    if not s.buf.startswith("{"): return s.fail_mark(origin, mark, ws + name + "[ARGS]" + ws2)
    origin.reset(); yield from _RawJsonObj().stream(s, s.alloc_call(name)); return True

def _kimi_call(s: _Stream, origin: _TextBuf, mark: str) -> Gen[bool]:
    """Validate and stream a Kimi K2 tool call section."""
    cb, ca, ce, se = "<|tool_call_begin|>", "<|tool_call_argument_begin|>", "<|tool_call_end|>", "<|tool_calls_section_end|>"
    ws = yield from s.collect_ws()
    if (m := (yield from s.peek_any((cb, "functions.")))) is None: return s.fail_mark(origin, mark, ws)
    bare = m == "functions."
    if bare:
        ident = yield from s.read_while(lambda c: not c.isspace() and c != "<")
        if (yield from s.peek_any((ca,))) is None: return s.fail_mark(origin, mark, ws + ident)
        s.buf = ident + s.buf
    origin.reset()
    while True:
        if not bare:
            if not (yield from s.skip_ws()) or (tok := (yield from s.peek_any((cb, se)))) is None: return True
            s.buf = s.buf[len(tok) :]
            if tok == se: return True
        bare = False
        if (raw := (yield from s.read_until(ca))) is None: return True
        raw = raw.strip(); name = _KIMI_RE.sub("", raw[10:] if raw.startswith("functions.") else raw).strip()
        if not name: return True
        if not (yield from s.skip_ws()):
            if not s.cut: s.emit_arg(s.alloc_call(name), "{}")
            return True
        if s.buf[0] == "{": yield from _RawJsonObj().stream(s, s.alloc_call(name))
        else: s.emit_arg(s.alloc_call(name), "{}")
        if not (s.eof and s.cut): yield from s.eat_opt(ce)

def _think_loop(
    s: _Stream, opened: str, *, open_think: str = "<think>", close_think: str = "</think>",
    call_mark: str = "", stop_marks: tuple[str, ...] = _STOPS, reopen_think: bool = False,
    think_call_nl: bool = True, handle_call: Callable[[_Stream, _TextBuf, str], Gen[bool]] | None = None,
) -> Gen[None]:
    """Shared thinking/text/call loop for tag- and mark-based formats."""
    state = _think_state(opened, open_think, close_think)
    at_bol = state == "thought" and (opened.endswith("\n") or opened.endswith(open_think))
    while True:
        if state == "start":
            if not (yield from s.skip_ws()): return
            if (yield from s.peek_any((open_think,))) is not None:
                s.buf, state, at_bol = s.buf[len(open_think) :], "thought", True
            else: state = "text"
        elif state == "thought":
            if at_bol and call_mark and think_call_nl and handle_call is not None:
                at_bol = False
                if (yield from s.peek_any((call_mark,))) is not None:
                    s.buf = s.buf[len(call_mark) :]
                    if (yield from handle_call(s, s.thought, call_mark)): state = "text"
                    continue
            cm = (f"\n{call_mark}" if think_call_nl else call_mark) if call_mark else ""
            if not (mark := (yield from s.scan_to((close_think,) + ((cm,) if cm else ()) + stop_marks, s.thought))): return
            if mark == close_think: s.thought.reset(); state = "text"
            elif cm and mark == cm and handle_call is not None and (yield from handle_call(s, s.thought, mark)): state = "text"
        else:
            marks = ((open_think,) if reopen_think else ()) + ((call_mark,) if call_mark else ()) + stop_marks
            if not (mark := (yield from s.scan_to(marks, s.text))): return
            if reopen_think and mark == open_think: s.text.reset(); state = "thought"
            elif call_mark and mark == call_mark and handle_call is not None: yield from handle_call(s, s.text, mark)

def _start_msg_loop(s: _Stream, opened: str, style: str) -> Gen[None]:
    """Framed <|start|>...<|message|> loop for muse and harmony."""
    is_muse = style == "muse"
    ends = ("<|eom|>", "<|eot|>") if is_muse else ("<|end|>", "<|return|>", "<|call|>")
    mode, hdr_open, hdr_mod, tool_name = "idle", "", "", ""
    def apply_hdr(hdr: str) -> None:
        nonlocal mode, tool_name
        m = _TO_RE.search(hdr)
        if is_muse: mode = "thought" if (m and m.group(1) == "self") else "text"
        elif m:
            n = m.group(1); tool_name = (n[10:] if n.startswith("functions.") else n).strip()
            mode = "call" if tool_name else "text"
        else: ch = _CHAN_RE.search(hdr); mode = "thought" if (ch and ch.group(1) == "analysis") else "text"
    if (pos := opened.rfind("<|start|>")) != -1 and not any(m in (tail := opened[pos + 9 :]) for m in ends):
        if (mp := tail.find("<|message|>")) != -1: apply_hdr(tail[:mp])
        else: mode, hdr_open = "header", tail
    while True:
        if mode == "idle":
            if not (yield from s.skip_ws()): return
            if (tok := (yield from s.peek_any(("<|start|>",) + ends + (() if is_muse else ("<|channel|>",))))) is None: mode = "text"
            elif tok in ("<|start|>", "<|channel|>"): s.buf, hdr_open, hdr_mod, mode = s.buf[len(tok) :], "", tok, "header"
            else: s.buf = s.buf[len(tok) :]
        elif mode == "header":
            body, mark = yield from s.read_until_any(("<|message|>", "\n"))
            if mark == "<|message|>": s.buf = s.buf[11:]; apply_hdr(hdr_open + hdr_mod + body); hdr_open = hdr_mod = ""
            elif mark == "\n":
                if hdr_mod: s.push(s.text, hdr_mod)
                s.buf, hdr_open, hdr_mod, mode = body + s.buf, "", "", "text"
            else:
                if not s.cut and (hdr_mod or body): s.push(s.text, hdr_mod + body)
                return
        elif mode == "call":
            if not (yield from s.skip_ws()):
                if not s.cut: s.emit_arg(s.alloc_call(tool_name), "{}")
                return
            if s.buf[0] == "{": yield from _RawJsonObj().stream(s, s.alloc_call(tool_name)); mode = "idle"
            elif (d := (yield from s.peek_any(("<|call|>", "<|end|>")))) is not None:
                s.emit_arg(s.alloc_call(tool_name), "{}"); s.buf, mode = s.buf[len(d) :], "idle"
            elif s.eof:
                if not s.cut: s.emit_arg(s.alloc_call(tool_name), "{}")
                return
            else: mode = "text"
        else:
            target = s.thought if mode == "thought" else s.text
            extra = ("<atem:function_calls>",) if (is_muse and mode == "text") else ()
            if not (mark := (yield from s.scan_to(extra + ("<|start|>",) + ends, target))): return
            if mark == "<atem:function_calls>": yield from _xml_call(s, _MUSE_SPEC, s.text, mark)
            else:
                target.reset()
                hdr_open, hdr_mod, mode = ("", "<|start|>", "header") if mark == "<|start|>" else ("", "", "idle")

def _inkling_loop(s: _Stream, opened: str) -> Gen[None]:
    """Inkling: <|message_model|>[name]<|content_...|>body<|end_message|>."""
    m_mod, m_thk, m_txt, m_cal = "<|message_model|>", "<|content_thinking|>", "<|content_text|>", "<|content_invoke_tool_json|>"
    m_end, m_stp = "<|end_message|>", "<|content_model_end_sampling|>"
    all_m, hdr_m = (m_mod, m_thk, m_txt, m_cal, m_end, m_stp), (m_thk, m_txt, m_cal, m_end, m_stp)
    mode, pref = "idle", ""
    if (pos := opened.rfind(m_mod)) != -1 and m_end not in (tail := opened[pos + len(m_mod) :]) and m_stp not in tail:
        mode = "thought" if m_thk in tail else "text" if m_txt in tail else "call" if m_cal in tail else "header"
    while True:
        if mode == "idle":
            if not (yield from s.skip_ws()): return
            if (m := (yield from s.peek_any(all_m))) is None: mode = "text"
            else:
                s.buf, pref = s.buf[len(m) :], (m if m == m_cal else "")
                mode = "header" if m == m_mod else "thought" if m == m_thk else "text" if m == m_txt else "call" if m == m_cal else "idle"
        elif mode == "header":
            _, mark = yield from s.read_until_any(hdr_m)
            if not mark: return
            s.buf, pref = s.buf[len(mark) :], ""
            mode = "thought" if mark == m_thk else "text" if mark == m_txt else "call" if mark == m_cal else "idle"
        elif mode == "call":
            ws = yield from s.collect_ws()
            if s.buf.startswith("{"):
                ok = yield from _stream_json_envelope(s, s.text, pref + ws, "args"); pref = ""
                if ok and not (s.eof and s.cut): yield from s.eat_opt(m_end)
                mode = "idle" if ok else "text"
            else:
                if not (s.eof and s.cut): s.push(s.text, pref); s.buf = ws + s.buf
                pref, mode = "", "text"
                if s.eof: return
        else:
            target = s.thought if mode == "thought" else s.text
            mark = yield from s.scan_to((m_end, m_stp, m_mod), target); target.reset()
            if not mark: return
            mode = "header" if mark == m_mod else "idle"

class Speech:
    """Split a model output stream into thought, text, and JSON tool-call events."""
    def __init__(self, style: str, tools: list[dict] | None, opened: str = "") -> None:
        self._s, self._done, self._ended = _Stream(tools), False, False
        xml = {"qwen": _QWEN_SPEC, "minimax": _MINIMAX_SPEC, "deepseek": _DEEPSEEK_SPEC}
        if style in xml:
            sp = xml[style]; gen: Gen[None] = _think_loop(self._s, opened, call_mark=sp.block_start, handle_call=lambda s, o, m: _xml_call(s, sp, o, m))
        elif style in ("muse", "harmony"): gen = _start_msg_loop(self._s, opened, style)
        elif style == "inkling": gen = _inkling_loop(self._s, opened)
        else:
            cfg: dict[str, dict[str, Any]] = {
                "glm": {"call_mark": "<tool_call>", "handle_call": _glm_call},
                "json": {"call_mark": "<tool_call>", "handle_call": _json_call},
                "gemma": {"open_think": "<|channel>thought", "close_think": "<channel|>", "call_mark": "<|tool_call>", "stop_marks": ("<turn|>", "<|eot|>"), "reopen_think": True, "think_call_nl": False, "handle_call": _gemma_call},
                "mistral": {"open_think": "[THINK]", "close_think": "[/THINK]", "call_mark": "[TOOL_CALLS]", "stop_marks": _STOPS + ("</s>",), "handle_call": _mistral_call},
                "kimi": {"call_mark": "<|tool_calls_section_begin|>", "handle_call": _kimi_call},
            }
            gen = _think_loop(self._s, opened, **cfg.get(style, {}))
        self._gen = gen; self._step()
    def _step(self) -> list[Event]:
        self._s.events.clear()
        if not self._done:
            try: next(self._gen)
            except StopIteration: self._done = True
        return list(self._s.events)
    def feed(self, text: str) -> list[Event]:
        """Feed the next piece of raw model output and return ready events."""
        if self._ended or self._done or not text: return []
        self._s.buf += text; return self._step()
    def end(self, cut: bool = False) -> list[Event]:
        """Finish the stream. Close open calls unless cut is True."""
        if self._ended: return []
        self._ended, self._s.eof, self._s.cut = True, True, cut
        out = self._step(); self._s.thought.reset(); self._s.text.reset(); return out
