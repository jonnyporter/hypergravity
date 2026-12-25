"""What may stand in a tool call, so that none can be broken.

For each family this knows the form of its calls and the schemas of the tools, one byte after the
other. Outside of a call everything is allowed. `take` is all that is asked for most tokens. Only
when the model wants something that can't stand there, `allowed` says what else can.
"""

from __future__ import annotations

from bisect import bisect_left
from collections import OrderedDict
from collections.abc import Callable, Iterable, Sequence
from functools import cache, cached_property, lru_cache
import html
import json
import re
import string
from typing import Protocol

import numpy as np

from .speech import think_state
from .speech.stream import schema_types
from .speech.tag_calls import DEEPSEEK, GLM, MINIMAX, MUSE, QWEN, Tags


class Vocabulary(Protocol):
    size: int

    def bytes_of(self, token: int) -> bytes: ...
    def encode(self, text: str) -> list[int]: ...


_BYTES = bytes(range(256))
_SPACE = b" \t\r\n"
_TRIM = _SPACE + b"\v\f\x1c\x1d\x1e\x1f"
_WIDE_SPACE = tuple(chr(i).encode() for i in range(128, 0x3001) if chr(i).isspace())
_DIGITS = b"0123456789"
_HEX = string.hexdigits.encode()


class _State:
    """A lazy byte transition table. Keeping the current node suffices for rollback.

    `outside` are text and thoughts, where anything may stand and an answer may end.
    """

    def __init__(self, build: Callable[[], dict[int, _State]], outside: bool = False) -> None:
        self.build, self.outside = build, outside
        self.marks: tuple[bytes, ...] = ()

    @cached_property
    def edges(self) -> dict[int, _State]:
        result = self.build()
        del self.build
        return result

    @cached_property
    def base(self) -> _State | None:
        if len(self.edges) > 128:
            common = self.edges.get(127)
            if common and sum(v is common for v in common.edges.values()) > 128:
                return common
        return None

    def read(self, data: bytes, start: int = 0) -> _State | None:
        here = self
        for byte in data[start:]:
            nxt = here.edges.get(byte)
            if nxt is None:
                return None
            here = nxt
        return here


def _lit(word: str | bytes, end: _State) -> _State:
    data = word.encode() if isinstance(word, str) else word
    if not data:
        return end
    return _State(lambda: {data[0]: _lit(data[1:], end)})


@lru_cache(maxsize=1024)
def _either(*options: _State) -> _State:
    """Delay a choice while several spellings share a prefix."""
    def build() -> dict[int, _State]:
        out: dict[int, _State] = {}
        for node in options:
            for c, nxt in node.edges.items():
                prev = out.get(c)
                out[c] = nxt if prev is None or prev is nxt else _either(prev, nxt)
        return out

    return options[0] if len(options) == 1 else _State(build)


def _space(end: _State, chars: bytes = _SPACE) -> _State:
    node = _State(lambda: end.edges | dict.fromkeys(chars, node), end.outside)
    return node


def _trim(end: _State) -> _State:
    """Speech uses str.isspace outside JSON, including after a possible closing mark."""
    node = _State(lambda: _overrides(end, [(s, node) for s in _WIDE_SPACE]).edges | dict.fromkeys(_TRIM, node))
    return node


def _scan(marks: dict[bytes, _State], outside: bool = False) -> _State:
    """Remember just the suffix that could still grow into a mark."""
    prefixes = {key[:i] for key in marks for i in range(len(key))}
    alphabet = set(b"".join(marks))

    @cache
    def at(tail: bytes) -> _State:
        def build() -> dict[int, _State]:
            edges = dict.fromkeys(_BYTES, at(b""))
            for c in alphabet:
                part = tail + bytes([c])
                if part in marks:
                    edges[c] = marks[part]
                else:
                    while part not in prefixes:
                        part = part[1:]
                    edges[c] = at(part)
            return edges
        return _State(build, outside)

    first = at(b"")
    first.marks = tuple(marks)
    return first


def _raw(close: str, followers: tuple[str, ...], end: _State) -> _State:
    """Speech keeps a closing tag in the value unless a legal follower confirms it."""
    marks = tuple(m.encode() for m in followers)

    def check(prefix: bytes) -> _State:
        def build() -> dict[int, _State]:
            back = value.read(prefix)
            assert back is not None
            edges = back.edges.copy()
            for mark in marks:
                if not mark.startswith(prefix):
                    continue
                c = mark[len(prefix)]
                part = mark[:len(prefix) + 1]
                if part in marks:
                    dest = end.read(part)
                    if dest is None:
                        edges.pop(c, None)
                    else:
                        edges[c] = dest
                else:
                    edges[c] = check(part)
            return edges
        return _State(build)

    value = _scan({close.encode(): _trim(check(b""))})
    return value


def _typed(schema: dict, close: str, followers: tuple[str, ...], tail: _State) -> _State:
    # A tag inside a nested JSON string can still end the XML parameter.
    finish = _lit(close, tail)
    start = _value(schema, _trim(finish), "xml")
    if schema_types(schema) <= {"boolean", "integer", "number", "null"}:
        return _trim(start)
    leaving = finish.edges[ord("<")]

    @cache
    def guard(node: _State, raw: _State) -> _State:
        if node is leaving:
            return node
        return _State(lambda: {c: guard(dest, raw.edges[c]) for c, dest in node.edges.items() if c in raw.edges})

    return _trim(guard(start, _raw(close, followers, _State(dict))))


class _Index:
    """Keep token IDs in byte order so a rejected prefix drops a whole interval."""

    def __init__(self, words: Vocabulary) -> None:
        self.words = words
        self.data = [words.bytes_of(i) for i in range(words.size)]
        order = sorted(range(words.size), key=self.data.__getitem__)
        self.ids = np.array(order, dtype=np.int32)
        self.sorted = [self.data[i] for i in order]
        self.flat = b"".join(self.sorted)
        self.ends = np.cumsum(list(map(len, self.sorted)))
        self.extras: dict[bytes, np.ndarray] = {}
        self.masks: OrderedDict[_State, np.ndarray | None] = OrderedDict()
        self.capacity = max(128, min(8192, 64 * 1024**2 // max(words.size, 1)))
        self.fixed: dict[_State, list[int]] = {}

    def _exceptions(self, key: bytes) -> np.ndarray:
        # A complete mark must occur before a file token could ever be rejected.
        if key not in self.extras:
            if len(key) == 256:
                pos = np.flatnonzero(np.frombuffer(self.flat.translate(key), dtype=np.bool_))
            else:
                pos = np.fromiter((m.start() for m in re.finditer(re.escape(key), self.flat)), dtype=np.int64)
            ids = self.ends.searchsorted(pos, side="right")
            self.extras[key] = ids[np.diff(ids, prepend=-1) > 0]
        return self.extras[key]

    def mask(self, state: _State) -> np.ndarray | None:
        if state in self.masks:
            self.masks.move_to_end(state)
            return self.masks[state]
        mask = np.empty(len(self.data), dtype=np.bool_)

        def visit(node: _State, prefix: bytes, lo: int, hi: int) -> None:
            depth = len(prefix)
            if hi - lo < 80 or depth > 64:
                for i in range(lo, hi):
                    mask[i] = node.read(self.sorted[i], depth) is not None
                return

            edges = node.edges
            base = node.base
            if base is None:
                mask[lo:hi] = False
                while lo < hi and len(self.sorted[lo]) == depth:
                    mask[lo] = True
                    lo += 1
                choices = edges.items()
            else:
                mask[lo:hi] = True
                for key in base.marks or (bytes(base.edges.get(c) is not base for c in _BYTES),):
                    special = self._exceptions(key)
                    if special.size:
                        left, right = special.searchsorted((lo, hi))
                        for i in special[left:right]:
                            mask[i] = base.read(self.sorted[i], depth) is not None
                choices = ((c, edges.get(c)) for c in _BYTES if edges.get(c) is not base.edges.get(c))
            for c, child in choices:
                part = prefix + bytes([c])
                a = bisect_left(self.sorted, part, lo, hi)
                if a == hi or not self.sorted[a].startswith(part):
                    continue
                b = bisect_left(self.sorted, prefix + bytes([c + 1]), a, hi) if c < 255 else hi
                if child is None:
                    mask[a:b] = False
                else:
                    visit(child, part, a, b)

        visit(state, b"", 0, len(mask))
        result = None
        if not mask.all():
            default = bool(mask[len(mask) // 2])
            result = np.full_like(mask, default)
            result[self.ids[np.flatnonzero(~mask if default else mask)]] = not default
            result.flags.writeable = False
        if len(self.masks) >= self.capacity:
            self.masks.popitem(last=False)
        self.masks[state] = result
        return result

    def certain(self, state: _State, most: int) -> list[int]:
        if state not in self.fixed:
            if len(self.fixed) >= 8192:
                self.fixed.clear()
            self.fixed[state] = self._fixed(state)
        return self.fixed[state][:most]

    def _fixed(self, state: _State) -> list[int]:
        data = bytearray()
        while len(state.edges) == 1 and len(data) < 1024:
            c, state = next(iter(state.edges.items()))
            data.append(c)
        if not data:
            return []
        # A token reaching into the next choice can change the previous cut too.
        limit = len(data)
        for i in range(len(data)):
            tail = bytes(data[i:])
            j = bisect_left(self.sorted, tail + b"\0")
            while j < len(self.sorted) and self.sorted[j].startswith(tail):
                if state.read(self.sorted[j], len(tail)) is not None:
                    limit = i
                    break
                j += 1
            if limit == i:
                break
        out: list[int] = []
        pos = 0
        for token in self.words.encode(data.decode("utf-8", "ignore")):
            part = self.data[token]
            pos += len(part)
            if not part or pos > limit or data[pos - len(part):pos] != part:
                break
            out.append(token)
        return out


def _overrides(base: _State | None, paths: list[tuple[bytes, _State]]) -> _State:
    """Replace exact paths in a fallback grammar, keeping all other keys legal."""
    def build() -> dict[int, _State]:
        edges = base.edges.copy() if base else {}
        groups: dict[int, list[tuple[bytes, _State]]] = {}
        for word, end in paths:
            if len(word) == 1:
                edges[word[0]] = end
            else:
                groups.setdefault(word[0], []).append((word[1:], end))
        for c, group in groups.items():
            edges[c] = _overrides(edges.get(c), group)
        return edges

    return _State(build, base is not None and base.outside) if paths else base or _State(dict)


def _escape(end: _State) -> _State:
    digits = end
    for _ in range(4):
        digits = _State(lambda dest=digits: dict.fromkeys(_HEX, dest))
    return _State(lambda: dict.fromkeys(b'"\\/bfnrt', end) | {117: digits})


def _quoted(options: dict[str, _State], extra: _State | None = None) -> _State:
    """JSON string including its quotes. Match decoded characters even in keys."""
    free: _State | None = None
    if extra:
        free = _State(lambda: dict.fromkeys(_BYTES[32:], free) | {34: extra, 92: _escape(free)})

    def match(tails: dict[str, _State]) -> _State:
        groups: dict[str, dict[str, _State]] = {}
        paths: list[tuple[bytes, _State]] = []
        for key, dest in tails.items():
            if key:
                groups.setdefault(key[0], {})[key[1:]] = dest
            else:
                paths.append((b'"', dest))
        for ch, group in groups.items():
            child = match(group)
            paths.append((json.dumps(ch, ensure_ascii=False)[1:-1].encode(), child))
            if ch == "/":
                paths.append((b"\\/", child))
            spelling = json.dumps(ch, ensure_ascii=True)[1:-1] if ord(ch) > 65535 else f"\\u{ord(ch):04x}"
            codes = [b""]
            for c in spelling.encode():
                codes = [s + bytes([x]) for s in codes for x in ((c, c - 32) if 97 <= c <= 102 else (c,))]
            paths.extend((code, child) for code in codes)
        return _overrides(free, paths)

    return _lit('"', match(options))


def _field(options: dict[str, _State], extra: _State | None, stop: str, *, trim: bool = True,
           forbidden: bytes = b"") -> _State:
    """Unescaped name, with optional space around it."""
    def match(tails: dict[bytes, _State]) -> _State:
        def build() -> dict[int, _State]:
            edges = base.edges.copy() if base else {}
            groups: dict[int, dict[bytes, _State]] = {}
            for key, dest in tails.items():
                if key:
                    groups.setdefault(key[0], {})[key[1:]] = dest
                else:
                    last = _lit(stop, dest)
                    edges.update(last.edges)
                    if trim:
                        trailing = _trim(_State(lambda: (base.edges if base else {}) | last.edges))
                        edges.update(trailing.edges)
            for c, group in groups.items():
                edges[c] = match(group)
            return edges
        return _State(build)

    base = None
    if extra is not None:
        if len(stop) == 1:
            base = _State(lambda: dict.fromkeys(_BYTES.translate(None, forbidden), base) | {ord(stop): extra})
        else:
            base = _scan({stop.encode(): extra})
    node = match({k.encode(): v for k, v in options.items()})
    return _trim(node) if trim else node


def _number(end: _State, integer: bool) -> _State:
    def digits(follow: _State) -> _State:
        loop = _State(lambda: follow.edges | dict.fromkeys(_DIGITS, loop))
        return _State(lambda: dict.fromkeys(_DIGITS, loop))

    tail = end
    if not integer:
        exponent = digits(end)
        sign = _State(lambda: exponent.edges | dict.fromkeys(b"+-", exponent))
        frac = _State(lambda: end.edges | dict.fromkeys(b"eE", sign))
        tail = _State(lambda: frac.edges | {46: digits(frac)})
    whole = digits(tail)
    start = _State(lambda: whole.edges | {48: tail})
    return _State(lambda: start.edges | {45: start})


def _types(schema: dict) -> set[str]:
    kind = schema.get("type", ())
    return {kind} if isinstance(kind, str) else set(kind)


def _fields(schema: dict) -> tuple[dict, dict | None]:
    extra = schema.get("additionalProperties", True)
    return schema.get("properties", {}), None if extra is False else extra if isinstance(extra, dict) else {}


def _value(schema: dict, end: _State, dialect: str = "json", close: str = "") -> _State:
    def build() -> dict[int, _State]:
        kinds = _types(schema)
        gemma = dialect == "gemma"
        alternatives = schema.get("anyOf") or schema.get("oneOf")
        if alternatives:
            return _either(*(_value(sub, end, dialect, close) for sub in alternatives)).edges
        enum = schema.get("enum")
        options: list[_State] = []
        strings: dict[str, _State] = {}
        if enum is not None:
            for v in enum:
                if isinstance(v, str):
                    strings[v] = end
                else:
                    options.append(_lit(json.dumps(v, separators=(",", ":")), end))
        else:
            if not kinds or "object" in kinds:
                options.append(_lit("{", _object(schema, end, gemma)))
            if not kinds or "array" in kinds:
                done = _lit("]", end)
                item = _value(schema.get("items", {}), _space(_either(done, _State(lambda: {44: more}))),
                              "gemma" if gemma else "json", "]")
                more = _space(item)
                options.append(_lit("[", _space(_either(done, item))))
            if not kinds or kinds & {"number", "integer"}:
                options.append(_number(end, "integer" in kinds and "number" not in kinds))
            if not kinds or "boolean" in kinds:
                options.extend(_lit(s, end) for s in ("true", "false"))
                if dialect != "json":
                    options.extend(_lit(s, end) for s in ("True", "False"))
            if not kinds or "null" in kinds:
                options.append(_lit("null", end))
                if dialect != "json":
                    options.append(_lit("None", end))
        if strings or (enum is None and (not kinds or "string" in kinds)):
            if gemma:
                if strings:
                    options.extend(_lit(_GQ + s + _GQ, end) for s in strings)
                else:
                    options.append(_lit(_GQ, _raw(_GQ, (",", close), end)))
            else:
                options.append(_quoted(strings, None if strings else end))
        return _either(*options).edges

    return _State(build)


_GQ = '<|"|>'


def _object(schema: dict, end: _State, gemma: bool = False) -> _State:
    props, extra = _fields(schema)
    need = frozenset(schema.get("required", ()))
    done = _lit("}", end)

    @cache
    def members(missing: frozenset[str], first: bool) -> _State:
        def build() -> dict[int, _State]:
            def pair(key: str, spec: dict) -> _State:
                left = missing.difference((key,))
                more = _lit(",", members(left, False))
                tail = _space(more if left else _either(done, more))
                value = _value(spec, tail, "gemma" if gemma else "json", "}")
                return _lit(":", _space(value))

            names = {k: pair(k, v) for k, v in props.items()}
            other = pair("", extra) if extra is not None else None
            choices: list[_State] = []
            if names or other:
                if gemma:
                    names = {k: _space(v) for k, v in names.items()}
                    if other:
                        other = _space(other)
                    choices.append(_gemma_keys(names, other))
                else:
                    choices.append(_quoted({k: _space(v) for k, v in names.items()},
                                           _space(other) if other else None))
            if first and not missing:
                choices.append(done)
            return _space(_either(*choices)).edges
        return _State(build)

    return members(need, True)


def _gemma_keys(names: dict[str, _State], other: _State | None) -> _State:
    keys = {k: v.edges[58] for k, v in names.items()}
    fallback = other.read(b":") if other else None
    bare = _field(keys, fallback, ":", forbidden=b"}")
    quoted = _field(names, other, _GQ, trim=False)
    key = _overrides(bare, [(_GQ.encode(), quoted)])
    return _State(lambda: {c: nxt for c, nxt in key.edges.items() if c not in b",}"})


def _xml(spec: Tags, tools: dict[str, dict], end: _State) -> _State:
    def tag(names: dict[str, _State], extra: _State | None = None, props: dict | None = None) -> _State:
        if not spec.attr_tags:
            return _field(names, extra, spec.key_end)
        if spec.unescape:
            names = {word: v for k, v in names.items()
                     for word in (html.escape(k), html.escape(k).replace("&#x27;", "&#39;"))}

        quoted = {k: _trim(_lit(">", v)) for k, v in names.items()}
        if spec.str_attr and props:
            for key, dest in names.items():
                kinds = schema_types(props[key])
                flag = "true" if "string" in kinds and kinds <= {"string", "null"} else "false"
                marked = _lit(f'string="{flag}"', quoted[key])
                quoted[key] = _trim(_either(_lit(">", dest), marked))
        other = _trim(_lit(">", extra)) if extra else None
        bare = _field(names, extra, ">", forbidden=_SPACE)
        value = _overrides(bare, [(q.encode(), _field(quoted, other, q, forbidden=b">")) for q in ("'", '"')])
        return _trim(_lit("name", _trim(_lit("=", _trim(value)))))

    def body(schema: dict) -> _State:
        props, extra = _fields(schema)
        followers = spec.param_open + (spec.invoke_end,)

        @cache
        def params(missing: frozenset[str]) -> _State:
            def build() -> dict[int, _State]:
                def value(key: str, param: dict) -> _State:
                    tail = params(missing.difference((key,)))
                    types = schema_types(param)
                    if not types or ("string" in types and types <= {"string", "null"}):
                        if "enum" in param:
                            done = _lit(spec.param_end, tail)
                            if spec.strip_nl:
                                done = _either(done, _lit("\n", done))
                            val = _either(*(_lit(v, done) for v in param["enum"] if isinstance(v, str)))
                            if spec.strip_nl:
                                val = _either(val, _lit("\n", val))
                        else:
                            val = _raw(spec.param_end, followers, tail)
                    else:
                        val = _typed(param, spec.param_end, followers, tail)
                    return _trim(_lit(spec.val_open, val)) if spec.val_open else val

                choices: list[_State] = []
                if props or extra is not None:
                    head = tag({k: value(k, v) for k, v in props.items()},
                               value("", extra) if extra is not None else None, props)
                    choices.extend(_lit(s, head) for s in spec.param_open)
                if not missing:
                    choices.append(_lit(spec.invoke_end, end if spec.val_open else again))
                return _trim(_either(*choices)).edges
            return _State(build)
        return params(frozenset(schema.get("required", ())))

    names = {name: body(schema) for name, schema in tools.items()}
    if spec.val_open:
        return _trim(_either(*(_lit(name, dest) for name, dest in names.items())))
    head = tag(names)
    invoke = _either(*(_lit(s, head) for s in spec.invoke_open))
    again = _trim(_either(invoke, _lit(spec.block_end, end)))
    return _trim(invoke)


_XML = {"muse": MUSE, "qwen": QWEN, "glm": GLM, "minimax": MINIMAX, "deepseek": DEEPSEEK}


def _embedded(inner: _State, done: _State, end: _State) -> _State:
    """Decode a quoted arguments object one byte at a time."""
    escaped = {ord(k): ord(v) for k, v in zip('"\\/bfnrt', '"\\/\b\f\n\r\t', strict=True)}

    @cache
    def at(node: _State) -> _State:
        def unicode(prefix: bytes) -> _State:
            def build() -> dict[int, _State]:
                out = {}
                for c in _HEX:
                    digits = prefix + bytes([c])
                    if len(digits) < 4:
                        out[c] = unicode(digits)
                    else:
                        point = chr(int(digits, 16))
                        dest = node.read(point.encode("utf-8", "surrogatepass"))
                        if dest:
                            out[c] = at(dest)
                return out
            return _State(build)

        def build() -> dict[int, _State]:
            edges = {c: at(dest) for c, dest in node.edges.items() if c >= 32 and c not in (34, 92)}
            if node is done:
                edges[34] = end
            slash = {c: at(node.edges[v]) for c, v in escaped.items() if v in node.edges}
            edges[92] = _State(lambda: slash | {117: unicode(b"")})
            return edges
        return _State(build)
    return _lit('"', at(inner))


def _envelope(tools: dict[str, dict], key: str, end: _State) -> _State:
    """If arguments come first, keep all tools whose schemas still fit."""
    done = _space(_lit("}", end))

    def pair(name: str, value: _State) -> _State:
        return _quoted({name: _space(_lit(":", _space(value)))})

    def args(schema: dict, tail: _State) -> _State:
        stop = _space(_State(dict))
        embedded = _space(_lit("{", _object(schema, stop)))
        return _either(_lit("{", _object(schema, tail)), _embedded(embedded, stop, tail))

    def after_name(schema: dict) -> _State:
        more = _lit(",", _space(pair(key, args(schema, done))))
        return _space(more if schema.get("required") else _either(more, done))

    def before_name(name: str, schema: dict) -> _State:
        tail = _space(_lit(",", _space(pair("name", _quoted({name: done})))))
        return args(schema, tail)

    names = _quoted({name: after_name(schema) for name, schema in tools.items()})
    arguments = _either(*(before_name(name, schema) for name, schema in tools.items()))
    return _lit("{", _space(_either(pair("name", names), pair(key, arguments))))


def _inkling(tools: dict[str, dict], opened: str) -> _State:
    model, invoke = b"<|message_model|>", b"<|content_invoke_tool_json|>"
    end, stop = b"<|end_message|>", b"<|content_model_end_sampling|>"
    back = _State(lambda: idle.edges, outside=True)
    call = _space(_envelope(tools, "args", _space(_lit(end, back))))
    frames = {model: _State(lambda: header.edges, outside=True), end: back, stop: back}
    text = _scan(frames, outside=True)
    marks = {invoke: call, b"<|content_text|>": text, b"<|content_thinking|>": text, end: back, stop: back}
    header = _scan(marks, outside=True)
    idle = _space(_overrides(text, list(marks.items())))
    if model.decode() in opened:
        return header.read(opened.rsplit(model.decode(), 1)[1].encode()) or idle
    return idle


def _framed(style: str, tools: dict[str, dict], opened: str) -> _State:
    start, msg = b"<|start|>", b"<|message|>"
    muse = style == "muse"
    ends = (b"<|eom|>", b"<|eot|>") if muse else (b"<|end|>", b"<|return|>", b"<|call|>")
    back = _State(lambda: idle.edges, outside=True)
    header = _State(lambda: head.edges, outside=True)
    frames = {start: header, **dict.fromkeys(ends, back)}
    if muse:
        call = _xml(MUSE, tools, _State(lambda: text.edges, outside=True))
        text = _scan({**frames, b"<atem:function_calls>": call}, outside=True)
        thought = _scan(frames, outside=True)
        idle = text
        recipient = _overrides(_scan({msg: text, b"\n": text}, outside=True), [
            (b"self" + msg, thought), (b"self ", _scan({msg: thought, b"\n": text}, outside=True)),
        ])
    else:
        text = _scan(frames, outside=True)
        idle = _space(_overrides(text, [(b"<|channel|>", header)]))
        finish = _either(_lit("<|call|>", back), _lit("<|end|>", back))

        def target(schema: dict) -> _State:
            body = _lit("{", _object(schema, _space(finish)))
            if not schema.get("required"):
                body = _either(body, finish)
            rest = _scan({msg: _space(body)})
            return _State(lambda: {c: rest.edges[c] for c in b" \t\r<|"})

        names = _either(*(_lit(name, target(schema)) for name, schema in tools.items()))
        recipient = _either(names, _lit("functions.", names))
    head = _scan({msg: text, b"to=": recipient, b"\n": text}, outside=True)
    if start.decode() in opened:
        return header.read(opened.rsplit(start.decode(), 1)[1].encode()) or idle
    return idle



def _kimi(tools: dict[str, dict], end: _State) -> _State:
    tail = _lit("<|tool_call_end|>", _State(lambda: more.edges))

    def args(schema: dict) -> _State:
        obj = _lit("{", _object(schema, _space(tail)))
        if not schema.get("required"):
            obj = _either(obj, tail)
        start = _lit("<|tool_call_argument_begin|>", _space(obj))
        digits = _State(lambda: start.edges | dict.fromkeys(_DIGITS, digits))
        return _either(start, _lit(":", _State(lambda: dict.fromkeys(_DIGITS, digits))))

    names = _either(*(_lit(k, args(v)) for k, v in tools.items()))
    bare = _lit("functions.", names)
    call = _lit("<|tool_call_begin|>", _space(_either(names, bare)))
    more = _space(_either(call, _lit("<|tool_calls_section_end|>", end)))
    return _space(_either(call, bare))


def _mistral(tools: dict[str, dict], end: _State) -> _State:
    names = [_lit(k + "[ARGS]", _space(_lit("{", _object(v, end)))) for k, v in tools.items()]
    done = _lit("]", end)
    tail = _space(_either(done, _lit(",", _State(lambda: item.edges))))
    item = _space(_envelope(tools, "arguments", tail))
    return _space(_either(*names, _envelope(tools, "arguments", end), _lit("[", _space(_either(done, item)))))


def _language(style: str, tools: dict[str, dict], opened: str) -> _State:
    if not tools or style == "plain":
        return _free()
    if style in ("muse", "harmony"):
        return _framed(style, tools, opened)
    if style == "inkling":
        return _inkling(tools, opened)
    spec = _XML.get(style)
    back = _State(lambda: text.edges, outside=True)
    if spec:
        mark = spec.block_start.encode()
        call = _xml(spec, tools, back)
    elif style == "json":
        mark = b"<tool_call>"
        call = _space(_envelope(tools, "arguments", _space(_lit("</tool_call>", back))))
    elif style == "kimi":
        mark, call = b"<|tool_calls_section_begin|>", _kimi(tools, back)
    elif style == "mistral":
        mark, call = b"[TOOL_CALLS]", _mistral(tools, back)
    elif style == "gemma":
        mark = b"<|tool_call>"
        after = _space(_lit("<tool_call|>", back))
        call = _space(_lit("call:", _either(*(
            _lit(name + "{", _object(schema, after, True)) for name, schema in tools.items()
        ))))
    else:
        return _free()
    text = _scan({mark: call}, outside=True)
    if style == "gemma":
        return text
    begin, close = ("[THINK]", "[/THINK]") if style == "mistral" else ("<think>", "</think>")
    thought = _scan({close.encode(): text, b"\n" + mark: call}, outside=True)
    mode = think_state(opened, begin, close)
    if mode == "thought":
        return thought.edges[10] if opened.endswith(("\n", begin)) else thought
    if mode == "start":
        return _space(_overrides(text, [(begin.encode(), thought.edges[10])]))
    return text


def _free() -> _State:
    node = _State(lambda: dict.fromkeys(_BYTES, node), outside=True)
    return node


def _tools(tools: list[dict]) -> dict[str, dict]:
    result: dict[str, dict] = {}
    for tool in tools:
        group = tool.get("type") == "namespace"
        prefix = tool["name"] + "." if group and tool.get("name") else ""
        for entry in tool.get("tools", []) if group else [tool]:
            fn = entry.get("function", entry)
            if fn.get("name"):
                result[prefix + fn["name"]] = fn.get("parameters") or {}
    return result


class Grammar:
    """A place in an answer. Answers with the same tools share what was worked out before."""

    _last: _Index | None = None
    _roots: OrderedDict[tuple[str, str, str], _State] = OrderedDict()

    def __init__(self, style: str, tools: list[dict], words: Vocabulary, opened: str = "", ends: Iterable[int] = ()) -> None:
        """`opened` are the first words of the answer, which the template has written. `ends` are
        the tokens that end an answer. In the middle of a call they can't."""
        self._index, self._ends = self.learn(words), frozenset(ends)
        key = style, json.dumps(tools), opened
        if key not in self._roots:
            if len(self._roots) >= 8:
                self._roots.popitem(last=False)
            self._roots[key] = _language(style, _tools(tools), opened)
        self._state: _State | None = self._roots[key]

    @classmethod
    def learn(cls, words: Vocabulary) -> _Index:
        """Takes a second, once for each vocabulary. Best done while the model is loaded."""
        if cls._last is None or cls._last.words is not words:
            cls._last = _Index(words)
            cls._roots.clear()
        return cls._last

    @property
    def inside(self) -> bool:
        """Whether a call has begun and is not complete."""
        return self._state is None or not self._state.outside

    def take(self, token: int) -> bool:
        """Goes on with this token, or stays where it is and says that it can't stand here."""
        after = self._after(token)
        if after is not None:
            self._state = after
        return after is not None

    def _after(self, token: int) -> _State | None:
        after = self._state.read(self._index.data[token]) if self._state and token < self._index.words.size else None
        return after if after is None or after.outside or token not in self._ends else None

    def took(self, tokens: Sequence[int]) -> None:
        for token in tokens:
            if self._state:
                self._state = self._state.read(self._index.data[token])

    def allowed(self) -> np.ndarray | None:
        if self._state is None:
            return np.zeros(self._index.words.size, dtype=np.bool_)
        mask = self._index.mask(self._state)
        if self._ends and self.inside:
            mask = np.ones(self._index.words.size, dtype=np.bool_) if mask is None else mask.copy()
            for end in self._ends:
                mask[end] = self._after(end) is not None
        return mask

    def certain(self, most: int = 32) -> list[int]:
        """What has to come next in any case, as the family itself would write it."""
        return self._index.certain(self._state, most) if self._state and self.inside and most > 0 else []

    def after(self, tokens: Sequence[int]) -> list[np.ndarray | None]:
        saved = self._state
        rows = []
        try:
            for token in tokens:
                self.took((token,))
                rows.append(self.allowed())
        finally:
            self._state = saved
        return rows
