"""Normalize checks into the expression being tested, relation and expectation."""

from __future__ import annotations

import re

from .lexer import Tokens
from .types import Check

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
          "tobe toequal tostrictequal isequalto be withaccuracy tobecloseto indelta",
    "ne": "ne notequal notequals notsame notstrictequal isnotequalto",
    "true": "true ok istrue betrue tobetruthy betruthy truthy",
    "false": "false isfalse befalse tobefalsy befalsy falsy",
    "defined": "notnil notnull isnonnull isnotnull tobedefined exists",
    "contains": "contains contain include includes tocontain tocontainequal tocontaintext",
    "raises": "throws throwserror raises rejects tothrow tothrowerror raiseerror",
    "lt": "lessthan tobelessthan",
    "le": "lessthanorequal tobelessthanorequal",
    "gt": "greaterthan tobegreaterthan",
    "ge": "greaterthanorequal tobegreaterthanorequal",
    "snapshot": "tomatchsnapshot tomatchinlinesnapshot",
    "fail": "fail panic",
}
_OP = {word: key for key, words in _OPS.items() for word in words.split()}
_NIL = {"nil": "nil", "benil": "nil", "null": "null", "tobenull": "null", "tobeundefined": "undefined"}
_GO_FAILURE = {"Fatal", "Fatalf", "Error", "Errorf", "Fail", "FailNow"}
_SCALAR = re.compile(r'''-?(?:\d[\w.]*|true|false|null|nil|".*"|'.*')\Z''', re.S)


def _negate(op: str) -> str:
    return _INVERSE.get(op, "not_" + op)


def _predicate(t: Tokens, start: int, end: int) -> tuple[str, str, str, str]:
    while start < end and t.at(start) == "(" and t.pair.get(start) == end - 1:
        start, end = start + 1, end - 1
    relation = None
    for i in t.top(start, end):
        if t.words[i] in {"||", "&&"}:
            return t.text(start, end), "true", "", ""
        if t.words[i] in _RELATIONS:
            relation = i
    if relation is not None:
        op = _RELATIONS[t.words[relation]]
        expected = t.text(relation + 1, end)
        if op in {"lt", "le"} and t.at(start) == "abs" and t.pair.get(start + 1) == relation - 1:
            for j in t.top(start + 2, relation - 1):
                if t.words[j] == "-" and j > start + 2:
                    return t.text(start + 2, j), "eq", t.text(j + 1, relation - 1), expected
        return t.text(start, relation), op, expected, ""
    if t.at(start) == "!":
        return t.text(start + 1, end), "false", "", ""
    if t.at(end - 1) == ")" and (left := t.pair.get(end - 1, -1)) >= start + 3:
        if t.at(left - 1) in {"contains", "includes", "include?"}:
            return t.text(start, left - 2), "contains", t.text(left + 1, end - 1), ""
    return t.text(start, end), "true", "", ""


def _go_check(t: Tokens, i: int, stop: int) -> Check | None:
    # t.Fatal reports the *failure* condition, often after a short declaration.
    block = next((n for n in t.top(i + 1, stop) if t.words[n] == "{"), stop)
    if block >= stop or t.at(block + 2) != "." or t.at(block + 3) not in _GO_FAILURE:
        return None
    mid = next((n for n in t.top(i + 1, block) if t.words[n] == ";"), i)
    actual, op, expected, tol = _predicate(t, mid + 1, block)
    if mid > i and t.at(i + 2) == ":=" and t.at(i + 1) == actual:
        actual = t.text(i + 3, mid)
    return Check(t.line(i), t.text(i, block), actual, _negate(op), expected, tol)


def _call(t: Tokens, start: int, stop: int) -> Check | None:
    word, i = t.words[start], start + 1
    invert = word.startswith("refute")
    if word in {"assert", "require"} and t.at(i) == ".":
        word = t.at(i + 1)
        i += 2
    if t.at(i) == "!":
        i += 1
    method = re.sub(r"^(?:XCTAssert|assert|refute|XCT)", "", word).lower().replace("_", "")
    if t.at(i) == "(" and i in t.pair:
        end = t.pair[i] + 1
        args = t.args(i + 1, end - 1)
    elif t.language == "rb":
        end = t.end_of_line(i, stop)
        args = t.args(i, end)
    elif t.language == "java" and word == "assert":
        end = t.end_of_line(i, stop)
        args = [(i, end)]
    else:
        return None
    if t.language == "go" and t.at(start + 1) == ".":
        args = args[1:]  # testify's first argument is testing.T.

    values = [t.text(a, b) for a, b in args]
    chained = word in {"expect", "assertThat"} and t.at(start - 1) != "#"
    if chained:
        while t.at(end) == "." and t.at(end + 1) in {
            "not", "resolves", "rejects", "to", "be", "deep", "have", "to_not", "not_to",
        }:
            if "not" in t.at(end + 1):
                invert = True
            end += 2
        if t.at(end) == ".":
            end += 1
        elif t.language != "rb":
            return None
        if end >= stop or t.at(end) in {";", "}"}:
            return None
        method = t.words[end].lower().replace("_", "")
        end += 1
        if t.at(end) == "(" and end in t.pair:
            values.extend(t.text(a, b) for a, b in t.args(end + 1, t.pair[end]))
            end = t.pair[end] + 1
        elif t.language == "rb":
            last = t.end_of_line(end - 1, stop)
            values.append(t.text(end, last))
            end = last

    op = _OP.get(method, method)
    actual, expected, third = (values + ["", "", ""])[:3]
    tolerance = ""
    if method in _NIL:
        op, expected = "eq", _NIL[method]
    elif op in {"", "true", "false", "expect", "require", "that"} and not chained and args:
        invert ^= op == "false"
        actual, op, expected, tolerance = _predicate(t, *args[0])
    elif op in {"eq", "ne", "raises"}:
        if not chained and t.language in {"java", "kt", "kts", "rb", "go"}:
            if t.language == "java" and actual.startswith('"') and third and not _SCALAR.fullmatch(third):
                expected, actual, third = expected, third, ""
            else:
                actual, expected = expected, actual
        if third.startswith("accuracy:") or _SCALAR.fullmatch(third) and third[:1].isdigit():
            tolerance = third.removeprefix("accuracy:").strip()
            if method == "tobecloseto" and tolerance.isdigit():
                tolerance = "1e-" + tolerance
    elif op in {"true", "false", "defined"}:
        expected = ""
    if invert:
        op = _negate(op)
    return Check(t.line(start), t.text(start, end), actual, op, expected, tolerance)


def checks(t: Tokens, first: int, stop: int) -> dict[int, Check]:
    result: dict[int, Check] = {}
    constants: dict[str, tuple[int, str]] = {}
    for i in range(first, stop):
        word = t.words[i]
        if word in {":=", "="} and i > first and t.at(i - 1).isidentifier():
            value = t.text(i + 1, t.end_of_line(i + 1, stop))
            if _SCALAR.fullmatch(value):
                constants[t.words[i - 1]] = (i - 1, value)
            else:
                constants.pop(t.words[i - 1], None)
        if t.language == "go" and word == "if":
            check = _go_check(t, i, stop)
        elif word.startswith(("assert", "XCTAssert", "refute")) or word in {
            "expect", "require", "XCTFail", "fail", "panic",
        }:
            if t.language == "go" and word not in {"assert", "require", "panic"}:
                continue
            if t.at(i - 2) in {"assert", "require"} and t.at(i - 1) == ".":
                continue
            if word == "require" and t.language != "go" and t.at(i - 1) != "#":
                continue
            check = _call(t, i, stop)
        else:
            continue
        if check:
            if check.expected in constants and check.actual != check.expected:
                bound, check.expected = constants[check.expected]
                check.line = t.line(bound)
                check.text = t.text(bound, t.end_of_line(bound, stop))
            result[i] = check
    return result
