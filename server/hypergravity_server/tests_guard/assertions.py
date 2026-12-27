"""Normalize checks into the expression being tested, relation and expectation."""

from __future__ import annotations

import re
from collections.abc import Iterator

from .lexer import Tokens
from .types import Check, filled

_RELATIONS = {
    "==": "eq", "===": "eq", "!=": "ne", "!==": "ne",
    "<": "lt", "<=": "le", ">": "gt", ">=": "ge",
}
_INVERSE = {
    "eq": "ne", "ne": "eq", "lt": "ge", "ge": "lt", "gt": "le", "le": "gt",
    "true": "false", "false": "true", "defined": "undefined", "undefined": "defined",
}
_OPS = {
    "eq": "eq equal eql equals same strictequal deepequal deepstrictequal "
          "tobe toequal tostrictequal isequalto be withaccuracy tobecloseto indelta tohavetext "
          "tohaveurl tohavetitle tohavevalue",
    "ne": "ne notequal notequals notsame notstrictequal isnotequalto",
    "true": "true ok istrue betrue tobetruthy betruthy truthy",
    "false": "false isfalse befalse tobefalsy befalsy falsy",
    "defined": "notnil notnull isnonnull isnotnull tobedefined exists unwrap",
    "contains": "contains contain include includes tocontain tocontainequal tocontaintext tohaveproperty",
    "part": "tomatchobject",
    "size": "tohavelength tohavecount havelength hassize havecount",
    "visible": "tobevisible",
    "attached": "tobeattached tobeinthedocument",
    "not_raises": "nothrow",
    "raises": "throws throwserror raises rejects tothrow tothrowerror raiseerror",
    "matches": "match matches tomatch",
    "lt": "lessthan tobelessthan",
    "le": "lessthanorequal tobelessthanorequal",
    "gt": "greaterthan tobegreaterthan",
    "ge": "greaterthanorequal tobegreaterthanorequal",
    "snapshot": "tomatchsnapshot tomatchinlinesnapshot",
    "called_with": "tohavebeencalledwith tohavebeencalledoncewith tohavebeenlastcalledwith tohavebeennthcalledwith",
    "called_times": "tohavebeencalledtimes tohavebeencalledonce",
    "called": "tohavebeencalled",
    "fail": "fail panic record",
}
_OP = {word: key for key, words in _OPS.items() for word in words.split()}
_CHECKS = {"expect", "require", "XCTFail", "XCTUnwrap", "fail", "panic", "record"}
_NIL = {"nil": "nil", "benil": "nil", "null": "null", "tobenull": "null", "tobeundefined": "undefined"}
_KNOWN = {"", "that", "all", *_OP, *_NIL}
_GO_FAILURE = {"Fatal", "Fatalf", "Error", "Errorf", "Fail", "FailNow"}
_SCALAR = re.compile(r'''-?(?:\d[\w.]*|true|false|null|nil|".*"|'.*')\Z''', re.S)
_TRUE = re.compile(r"^(?:true|1|Bool\(true\))$|\|\|\s*true$")
_EVERY = re.compile(r"(.+?)\??\.(?:every|allSatisfy|all)\b")
_WAIT = re.compile(r"^(?:(?:try|await)[?!]?\s+)+")
_KEYWORD = frozenset("try await new return let const var val mut in of is as not true false nil null undefined None self this".split())
# Values pass through these unchanged enough to say where they come from.
_PASSES = frozenset(
    "XCTUnwrap require String Int Double Float Array Set Dictionary Number Boolean abs round min max len str sorted Some Ok".split())

_DEFINES = {"func", "fn", "fun", "function", "def", "new"}
_FLOW = _DEFINES | {"if", "for", "while", "switch", "catch", "return", "guard", "match", "when", "unless", "elsif", "super", "in"}
_FRAMEWORK = {"self", "this", "Assert", "Assertions", "assert", "require", "Kernel", "kotlin", "test"}
_HELPING = re.compile(r"assert|verify|check|expect|should", re.I)

Values = dict[str, tuple[int, int]]


def origin(t: Tokens, first: int, stop: int, values: Values) -> frozenset[str]:
    """The names a value comes from. Arguments of a call don't count: they go into it."""
    found: set[str] = set()
    todo = [(first, stop)]
    seen: set[str] = set()
    while todo:
        first, stop = todo.pop()
        for i in t.top(first, stop):
            word, after = t.words[i], t.at(i + 1)
            if word in {"(", "{", "["} and i in t.pair:
                before = t.at(i - 1)
                if i == first or not (before.isidentifier() or before in {")", "]", "?", ">"}) or before in _KEYWORD:
                    todo.append((i + 1, t.pair[i]))
            elif not (word[0].isalpha() or word[0] in "_$") or word in _KEYWORD:
                continue
            elif after == "(" and i + 1 in t.pair:
                if word in _PASSES:
                    todo.append((i + 2, t.pair[i + 1]))
                else:
                    found.add(word + "(")
            elif t.at(i - 1) in {".", "?."} or after == ":":
                continue
            elif word in values:
                if word not in seen:
                    seen.add(word)
                    todo.append(values[word])
            else:
                found.add(word)
    return frozenset(found)


def _method(word: str) -> str:
    return re.sub(r"^(?:XCTAssert|assert|refute|XCT)", "", word).lower().replace("_", "")


def _negate(op: str) -> str:
    return _INVERSE.get(op, "not_" + op)


def _predicate(t: Tokens, start: int, end: int) -> Iterator[tuple[int, int, str, str, str]]:
    """Where the tested value stands, the relation, what it is compared with, and the tolerance."""
    while start < end and t.at(start) == "(" and t.pair.get(start) == end - 1:
        start, end = start + 1, end - 1
    joints = [i for i in t.top(start, end) if t.words[i] in {"||", "&&"}]
    if joints:
        if all(t.words[i] == "&&" for i in joints):
            for a, b in zip([start, *(i + 1 for i in joints)], [*joints, end]):
                yield from _predicate(t, a, b)
        else:
            yield start, end, "true", "", ""
        return
    relation = next((i for i in t.top(start, end) if t.words[i] in _RELATIONS), None)
    if relation is not None:
        op = _RELATIONS[t.words[relation]]
        expected = t.text(relation + 1, end)
        if op in {"lt", "le"} and t.at(start) == "abs" and t.pair.get(start + 1) == relation - 1:
            for j in t.top(start + 2, relation - 1):
                if t.words[j] == "-" and j > start + 2:
                    yield start + 2, j, "eq", t.text(j + 1, relation - 1), expected
                    return
        yield start, relation, op, expected, ""
    elif t.at(start) == "!":
        yield start + 1, end, "false", "", ""
    elif t.at(end - 1) == ")" and (left := t.pair.get(end - 1, -1)) >= start + 3 and (
            t.at(left - 1) in {"contains", "includes", "include?"}):
        yield start, left - 2, "contains", t.text(left + 1, end - 1), ""
    else:
        yield start, end, "true", "", ""


def _made(t: Tokens, start: int, end: int, a: int, b: int, op: str, expected: str, tolerance: str,
          values: Values) -> Check:
    def held(name: str) -> str | None:
        return _WAIT.sub("", t.text(*values[name])) if name in values else None

    while a < b and t.words[a] in {"try", "await", "?"}:
        a += 1
    actual = t.text(a, b)
    line = t.line(start)
    if op in {"contains", "eq"} and actual[:1] == "[" and expected and expected[0] not in "[\"'" and not _SCALAR.fullmatch(expected):
        return Check(line, t.text(start, end), expected, op, actual, whole=filled(expected, held), origin=frozenset({expected}))
    if expected in values and actual != expected:
        first, stop = values[expected]
        value = t.text(first, stop)
        if _SCALAR.fullmatch(value) or t.at(first) in {"[", "{"}:
            expected, line = value, t.line(first)
    whole = filled(actual, held)
    empty = ""
    if op in {"eq", "le", "ge"} and actual and (actual == expected or whole == filled(expected, held)):
        # A list or a sum that starts with nothing may have grown since.
        used = any(name in t.words[values[name][1]:start] for name in set(re.findall(r"\w+", actual)) & values.keys())
        empty = "same" if actual == expected else "twin" if "(" in whole else "" if used else "always"
    elif op == "true" and _TRUE.search(actual) or op == "false" and actual in {"false", "0"} or op == "contains" and expected == '""':
        empty = "always"
    over = m[1] if (m := _EVERY.match(actual)) else ""
    awaited = t.at(start - 1) in {"await", "return", "=>"} or t.at(a - 1) == "await" or (
        t.at(a) in values and t.at(values[t.words[a]][0]) in {"await", "try"} and "await" in t.words[values[t.words[a]][0]:][:2])
    return Check(line, t.text(start, end), actual, op, expected, tolerance, whole, origin(t, a, b, values),
                 empty=empty, awaited=awaited, over=over)


def _go_check(t: Tokens, i: int, stop: int, values: Values) -> Iterator[Check]:
    # t.Fatal reports the *failure* condition, often after a short declaration.
    block = next((n for n in t.top(i + 1, stop) if t.words[n] == "{"), stop)
    if block >= stop or t.at(block + 2) != "." or t.at(block + 3) not in _GO_FAILURE:
        return
    mid = next((n for n in t.top(i + 1, block) if t.words[n] == ";"), i)
    if mid > i and t.at(i + 2) == ":=":
        values[t.at(i + 1)] = (i + 3, mid)
    for a, b, op, expected, tol in _predicate(t, mid + 1, block):
        if b == a + 1 and mid > i and t.at(i + 1) == t.at(a) != expected:
            a, b = i + 3, mid
        yield _made(t, i, block, a, b, _negate(op), expected, tol, values)


def _call(t: Tokens, start: int, stop: int, values: Values) -> Iterator[Check]:
    word, i = t.words[start], start + 1
    invert = word.startswith("refute")
    if word in {"assert", "require"} and t.at(i) == ".":
        word = t.at(i + 1)
        i += 2
    if t.at(i) == "!":
        i += 1
    method = _method(word)
    if t.at(i) == "(" and i in t.pair:
        end = t.pair[i] + 1
        args = t.args(i + 1, end - 1)
    elif t.language == "rb" or t.language == "java" and word == "assert":
        end = t.end_of_line(i, stop)
        args = t.args(i, end) if t.language == "rb" else [(i, end)]
    else:
        return
    if t.language == "go" and t.at(start + 1) == ".":
        args = args[1:]  # testify's first argument is testing.T.

    spans = list(args)
    chained = word in {"expect", "assertThat"} and t.at(start - 1) != "#"
    promise = False
    if chained:
        while t.at(end) == "." and t.at(end + 1) in {
            "not", "resolves", "rejects", "to", "be", "deep", "have", "to_not", "not_to", "soft",
        }:
            if "not" in t.at(end + 1):
                invert = True
            promise |= t.at(end + 1) in {"resolves", "rejects"}
            end += 2
        if t.at(end) == ".":
            end += 1
        elif t.language != "rb":
            return
        if end >= stop or t.at(end) in {";", "}"}:
            return
        method = t.words[end].lower().replace("_", "")
        end += 1
        if t.at(end) != "(" and re.match(r"to[A-Z]", t.words[end - 1]):
            return  # Named, but not called.
        if t.at(end) == "(" and end in t.pair:
            spans.extend(t.args(end + 1, t.pair[end]))
            end = t.pair[end] + 1
        elif t.language == "rb":
            last = t.end_of_line(end - 1, stop)
            spans.append((end, last))
            end = last

    op = _OP.get(method, method)
    if not chained and args and t.at(args[0][0]) == "throws" and t.at(args[0][0] + 1) == ":":
        # Swift Testing: #expect(throws: Problem.self) { try work() }
        if t.at(end) == "{" and end in t.pair:
            yield _made(t, start, end, end + 1, t.pair[end], "raises", t.text(args[0][0] + 2, args[0][1]), "", values)
        return
    if not chained and args and op in {"", "true", "false", "expect", "require", "that"}:
        parts = list(_predicate(t, *args[0]))
        if word == "require" and [p[2] for p in parts] == ["true"]:
            parts = [(*parts[0][:2], "defined", "", "")]
        for a, b, relation, expected, tolerance in parts:
            relation = _negate(relation) if invert ^ (op == "false") else relation
            yield _made(t, start, end, a, b, relation, expected, tolerance, values)
        return
    texts = [t.text(a, b) for a, b in spans] + ["", "", ""]
    expected, third, tolerance = texts[1], texts[2], ""
    a, b = spans[0] if spans else (end, end)
    if method in _NIL:
        op, expected = "eq", _NIL[method]
    elif op in {"eq", "ne", "raises"}:
        if not chained and t.language in {"java", "kt", "kts", "rb", "go"} and len(spans) > 1:
            if t.language == "java" and texts[0].startswith('"') and third and not _SCALAR.fullmatch(third):
                (a, b), expected, third = spans[2], texts[1], ""
            else:
                (a, b), expected = spans[1], texts[0]
        if method == "tobecloseto":
            tolerance = f"1e-{third or 2}" if not third.startswith("-") else f"1e{third[1:]}"
        elif third.startswith("accuracy:") or _SCALAR.fullmatch(third) and third[:1].isdigit():
            tolerance = third.removeprefix("accuracy:").strip()
        if op == "raises" and not chained and t.language == "swift":
            expected = ""
    elif op in {"true", "false", "defined"}:
        expected = ""
    if op == "called_times" and not expected:
        expected = "1"
    check = _made(t, start, end, a, b, _negate(op) if invert else op, expected, tolerance, values)
    check.awaited = check.awaited or not promise
    if method in {"tohaveurl", "tohavetitle"}:  # Of a page, not the page itself.
        check.actual, check.whole = (f"{text}.{method[6:]}" for text in (check.actual, check.whole))
    yield check


def _chain(t: Tokens, i: int, first: int) -> int:
    """Where the expression begins that something is called on."""
    while i - 2 >= first and t.at(i - 1) in {".", "?."}:
        k = i - 2
        while k > first and t.words[k] in {"?", "!", ")", "]"}:
            k = t.pair[k] - 1 if t.words[k] in {")", "]"} and k in t.pair else k - 1
        if not t.words[k].isidentifier() and t.words[k][:1] not in "\"'`":
            break
        i = k
    return i


def checks(t: Tokens, first: int, stop: int, values: Values) -> list[tuple[int, Check]]:
    """Every check from here to there. The values grow with each variable on the way."""
    result: list[tuple[int, Check]] = []
    for i in range(first, stop):
        word = t.words[i]
        if word in {":=", "="} and i > first:
            bind(t, i, stop, values)
        elif t.language == "go" and word == "if":
            result.extend((i, c) for c in _go_check(t, i, stop, values))
        elif (word in _CHECKS or word.startswith(("assert", "XCTAssert", "refute")) and _method(word) in _KNOWN) and not (
                t.at(i - 1) in {".", "?."} and word not in _CHECKS and t.at(i - 2) not in _FRAMEWORK):  # Then it is one of their own.
            if (t.language == "go" and word not in {"assert", "require", "panic"}
                    or t.at(i - 2) in {"assert", "require"} and t.at(i - 1) == "."
                    or word == "require" and t.language != "go" and t.at(i - 1) != "#"
                    or word == "record" and t.at(i - 2) != "Issue"
                    or t.at(i - 1) in {"func", "fn", "fun", "function", "def"}):
                continue
            result.extend((i, c) for c in _call(t, i, stop, values))
        elif t.at(i + 1) == "(" and i + 1 in t.pair and word not in _FLOW and t.at(i - 1) not in _DEFINES:
            end = t.pair[i + 1]
            args = tuple(t.text(a, b) for a, b in t.args(i + 2, end))
            if word == "confirmation":
                count = next((a.split(":", 1)[1].strip() for a in args if a.startswith("expectedCount")), "1")
                result.append((i, Check(t.line(i), t.text(i, end + 1), "confirmation", "called_times", count)))
            elif t.at(i - 1) not in {".", "?."} or t.at(i - 2) in {"self", "this"} or _HELPING.search(word):
                loose = t.at(i - 1) == "?." or t.at(i - 1) == "." and t.at(i - 2) == "?"
                start = _chain(t, i, first)
                on = t.text(start, i - 1 - (t.at(i - 2) == "?")) if start < i else ""
                result.append((i, Check(t.line(i), t.text(i, end + 1), word, "call", whole=on, args=args,
                                        gate="optional" if loose else "", gate_line=t.line(i))))
    return result


def bind(t: Tokens, i: int, stop: int, values: Values) -> list[str]:
    """Note what the variables before an equals sign hold."""
    names: list[str] = []
    k = i - 1
    line = t.line(i)
    if t.at(k - 1) in {".", "?."} and t.at(k - 2) not in {"self", "this"}:
        return []  # A part of something changes. It is still the same thing.
    if t.at(k) == "]" and t.at(t.pair.get(k, k) - 1) not in {"let", "const", "var", "val", ";", "}", "{", ":"} and (
            t.line(t.pair.get(k, k) - 1) == line):
        return []
    while k >= 0 and t.line(k) == line and t.words[k] not in {";", "&&", "||", "return"}:
        word = t.words[k]
        if word == ":" and names:
            names = []  # What stood behind it was the type.
        elif word in {"let", "const", "var", "val", "if", "for", "switch"}:
            break
        elif word in {"(", "{", ","} and t.at(k - 1) in {"if", "guard", "while"}:
            break
        elif word.isidentifier() and t.at(k - 1) not in {".", "?."}:
            names.append(word)
        k -= 1
    stop = t.end_of_line(i + 1, stop)
    if t.at(k) in {"let", "var"} and t.at(k - 1) in {"if", "guard", "while", ",", "else"}:
        stop = next((n for n in t.top(i + 1, stop) if t.words[n] in {",", "{", "else"}), stop)
    elif t.at(k) in {"if", "for", "switch"}:
        stop = next((n for n in t.top(i + 1, stop) if t.words[n] in {";", "{"}), stop)
    for name in names:
        values[name] = (i + 1, stop)
    return names
