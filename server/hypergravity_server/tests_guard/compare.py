"""Match checks across the whole change before reporting what disappeared.

A finding is clear only when nothing in the change explains it: the code it is about is still there,
and what stands in the place of the check can't fail, or accepts nearly anything.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from functools import cache, cached_property

from . import python, reader, runners, source
from .code import Code
from .lexer import JS
from .types import UNREADABLE, Check, Finding, Report, Suite, Test, filled

_CODE = JS | {"py", "swift", "rb", "go", "rs", "java", "kt", "kts"}
_SHELL = {"sh", "bash", "zsh", "bats", "command"}
_WORD = re.compile(r"[^\W\d]\w*")
_CALL = re.compile(r"\b(\w+)\s*\(")
_LITERAL = re.compile(r"""'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"|-?\b\d[\d_.]*\b""")
_PIECE = re.compile(r"""'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"|\w+|\S""")
_LIMIT = re.compile(r"\b(?:timeout|timeoutMs|timeLimit)\s*[:=(]\s*([\d._]+)", re.I)
_FIX = re.compile(r"\b(?:fix|repair|mend|regression)\b", re.I)
_STAYS = re.compile(r"\b(?:without (?:changing|touching|breaking)|preserv\w+|keep(?:ing)?|still|unchanged)\b((?:[^.;\n]|\.(?=\d))*)", re.I)
_ANYTHING = re.compile(r"\bexpect\.(?:any|anything|objectContaining|arrayContaining|string\w+)\(|\b(?:mock\.)?ANY\b")
_ANY_ERROR = {"", "Exception", "BaseException", "(any Error).self", "Error.self", "any Error.self", "Throwable.class", "Error"}
_DEFAULT = re.compile(r"(?:\?\?|\|\||\bor\b|\bunwrap_or\()(.+?)\)*$")
_LOSSY = {"round", "int", "abs", "bool", "len", "floor", "trunc", "rounded", "Int", "count", "length"}
_OPENS = re.compile(r"\bXCTUnwrap\(|#require\(")
_STAND_IN = re.compile(r"fake|mock|stub|dummy|double|(?:^|[./_])(?:tests?|specs?|support|fixtures?|helpers)(?:$|[./_])", re.I)
_HELPING = re.compile(r"(?:XCT)?(?:[aA]ssert|[vV]erify|[cC]heck|[eE]xpect(?!ation)|[rR]equire|should)")
_MAKES = {"init", "constructor", "__init__"}  # Called by the name of the type.
_SETUP = {"setUp", "setUpWithError", "setUpClass", "setup_method", "setup_module", "beforeEach", "beforeAll"}
_ENDS = tuple("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_)]")
_NOTHING = {"[]", "[:]", "{}", '""', "()", "set()", "dict()", "list()"}
_NO_STEP = re.compile(r"(?:await\s+)?(?:self\.)?(?:assert|expect|XCTAssert|#expect|#require)|[(\[{\"'}\])]")
_SELF = re.compile(r"\b(?:self|this)\.")
_CATCHES = re.compile(r"\bexcept\b(?:\s*:|[^:\n]*\b(?:AssertionError|Exception|BaseException)\b)|\bcatch\b|\brescue\b")
_SIZE = re.compile(r"\.(?:count|length|size\(\)|len\(\))$|^len\((.*)\)$")
_SUM = re.compile(r"-?\d[\d_]*(?:\.\d+)?(?:[-+*]\d[\d_]*(?:\.\d+)?)+")
_NETWORK = re.compile(
    r"\broute\.fulfill\(|\bnock\(|\brespx\.|\bresponses\.add\(|\brequests_mock\b|\bfetchMock\b|\bhttp\.(?:get|post|put|delete)\([^)]*=>|"
    r"\bstubGlobal\(\s*[\"']fetch|\bglobal(?:This)?\.fetch\s*=|\bURLProtocol\.registerClass\(")
_PROPERTY = re.compile(r"\bgiven\(|\bproperty\(|\bproptest\b|\bquickcheck\b|\bforAll\(|\bfc\.")
_PATTERN = re.compile(
    r"re\.(?:fullmatch|match|search)\(([^,]+),(.+)\)$|(?:(\w*[A-Z_]\w*)\.(?:fullmatch|match|search)|(/.+/\w*|\w+)\.test)\((.+)\)$|"
    r"(.+)\.(?:wholeMatch|firstMatch|prefixMatch)\(of:(.+)\)$")
_FIRST = re.compile(r"\.(?:first\(\)|nth\(0\)|first|\[0\])$")
_GIVEN = re.compile(r"""\b\w+\((?=[^()]*["'\d])[^()]*\)""")
_PROMISE = re.compile(
    r"\.(?:is(?:Visible|Hidden|Enabled|Disabled|Checked|Editable)|textContent|innerText|innerHTML|inputValue|getAttribute|allTextContents|title)"
    r"\([^()]*\)$")
_ENV = re.compile(r"""\b(?:setenv|putenv|stubEnv)\(\s*["'](\w+)|\benviron\[["'](\w+)["']\]\s*=|\bprocess\.env\.(\w+)\s*=(?!=)""")
_COLUMNS = re.compile(r"\.each`([\w\s|]+?)\n[^`]*`\s*\([^{]*?\(\s*\{([\w\s,]*)\}")
_LABEL = re.compile(r"([^\W\d]\w*)\s*(?:=(?!=)|:(?!:))\s*(.*)$", re.S)
_ASSERTS = re.compile(r"(?:XCTAssert\w*|XCTFail|XCTUnwrap|expect|assert|assert(?:Equal|True|False|In|Raises|That|Equals|Throws))$")
# How much a relation says about the same value, from "it is there" to "it is exactly this".
_SAYS = {"some": 2, "false": 6, "nil": 6, "empty": 6, "defined": 1, "called": 1, "attached": 1, "visible": 4, "ne": 2, "not_in": 2, "true": 2, "lt": 3, "le": 3, "gt": 3, "ge": 3, "contains": 4,
         "part": 4, "matches": 4, "size": 4, "called_times": 5, "snapshot": 5, "eq": 6, "called_with": 6}
# Where a check stands that says nothing when the code is wrong.
_HIDDEN = {
    "caught": ("check_weakened", "When the code does not fail, nothing is checked."),
    "dead": ("check_weakened", "The check is not reached any more."),
    "swallow": ("error_swallowed", "An error can now leave the check without failing the test."),
}
_WEIGHT = {"": 0, "conditional": 1, "optional": 2, "caught": 2, "dead": 3, "swallow": 4}

Key = tuple[str, str, str, str]


def _collected(path: str) -> bool:
    """Whether the usual runners look for tests in it."""
    name = path.rsplit("/", 1)[-1]
    if name.endswith(".go"):
        return name.endswith("_test.go") and not any(
            part == "testdata" or part.startswith(("_", ".")) for part in path.split("/") if part != ".")
    if name.endswith(".py"):
        return name.startswith("test") or name.endswith("_test.py")
    if name.rsplit(".", 1)[-1] in JS:
        return "__tests__/" in path or bool(re.search(r"(^|[._-])(spec|test)[._-]", name))
    return True


_MARK = {
    "py": re.compile(r"\b(?:def test|import pytest|from pytest|unittest|__test__)|\bassert\b"),
    "swift": re.compile(r"@Test\b|\bXCTest\b|\bXCTAssert|#expect\b|^import Testing\b", re.M),
    "rs": re.compile(r"#\[(?:\w+::)*(?:test|rstest|cfg\(test\))"),
    "go": re.compile(r"\*testing\."),
    "rb": re.compile(r"\b(?:RSpec|[xf]?describe|[xf]?it|assert\w*|def test\w*)\b"),
}
_JAVA = re.compile(r"@(?:\w*Test|TestFactory)\b|\bTestCase\b")
_HINT = {"swift": ("Test", "XCTAssert", "#expect"), "java": ("Test",), "kt": ("Test",)}  # Found faster than an expression.
_JS = re.compile(r"\b(?:describe|it|test|expect|jest|vi|assert)\b")
_HELPS = re.compile(r"(?:^|/)(?:tests?|specs?|__tests__|\w*Tests)/|(?:^|/)conftest\.py$")


def _is_test(path: str, text: str) -> bool:
    ext = path.rsplit(".", 1)[-1]
    if ext not in _CODE:
        return ext in _SHELL
    return bool(_HELPS.search(path)) or (_collected(path) or ext not in JS | {"py"}) and any(
        hint in text for hint in _HINT.get(ext, ("",))) and bool(_MARK.get(ext, _JS if ext in JS else _JAVA).search(text))


def _number(value: str) -> float | None:
    if re.search(r"\binf(?:inity)?\b|greatestFiniteMagnitude|MAX", value, re.I):
        return float("inf")
    try:
        return float(value.replace("_", ""))
    except ValueError:
        return None


def _literals(text: str) -> set[str]:
    return {s.strip("'\"") for s in _LITERAL.findall(text)}


@cache
def _plain(text: str) -> str:
    """The same expression in another layout, with other quotes or waited for in another way."""
    parts = _PIECE.findall(text)
    while parts and parts[0] in {"try", "await", "self", "this"} and len(parts) > 1:
        parts = parts[2 if parts[1] in {".", "?", "!"} else 1:]
    joined = ""
    for i, part in enumerate(parts):
        if part in {"?", "!"} and joined[-1:] in _ENDS and (i + 1 == len(parts) or parts[i + 1] in {".", "[", "(", ")", ",", "]"}):
            continue  # That there may be nothing doesn't make it another value.
        if part[0] == "'" and '"' not in part:
            part = f'"{part[1:-1]}"'
        if part in {")", "]", "}"}:
            joined = joined.removesuffix(",")
        elif joined[-1:].isalnum() and part[0].isalnum():
            joined += " "
        joined += part
    for opened in ("#require(", "XCTUnwrap("):
        while (at := joined.find(opened)) >= 0:
            depth, end = 1, at + len(opened)
            while end < len(joined) and depth:
                depth += (joined[end] == "(") - (joined[end] == ")")
                end += 1
            joined = joined[:at].removesuffix("try ") + joined[at + len(opened):end - 1] + joined[end:]
    return joined


@cache
def _shape(text: str) -> str:
    """The expression without its texts and numbers."""
    return _LITERAL.sub("0", text)


@cache
def _pieces(text: str) -> list[str]:
    return _PIECE.findall(text)


def _key(c: Check, *, whole: bool = True) -> Key:
    if c.op == "call":
        return c.actual, c.op, ",".join(map(_plain, c.args)), ""
    if c.op == "case":
        return "\0".join(_LITERAL.findall(f"{c.actual},{c.expected}")) or _plain(c.text), c.op, "", ""
    op, expected = c.op, _plain(c.expected)
    actual = _plain(c.whole or c.actual) if whole else _plain(c.actual)
    if op in {"true", "defined"} or op == "ne" and expected in {"None", "nil", "null"}:
        if match := _PATTERN.match(actual):
            actual, op, expected = match[2] or match[5] or match[6], "matches", match[1] or match[4] or match[3] or match[7] or ""
    if expected in {"nil", "null", "None", "undefined"} and op in {"eq", "ne"}:
        op, expected = "nil" if op == "eq" else "defined", ""
    elif expected in {"true", "True"} and op == "eq":
        op, expected = "true", ""
    elif expected in {"false", "False"} and op == "eq":
        op, expected = "false", ""
    elif _SUM.fullmatch(expected):
        expected = _sum(expected)
    if op == "eq" and re.fullmatch(r"/.+/\w*", expected):
        op = "matches"
    if (op, expected) in {("gt", "0"), ("ne", "0"), ("ge", "1")} and _SIZE.search(actual) or op == "ne" and expected in _NOTHING:
        actual, op, expected = _SIZE.sub(lambda m: m[1] or "", actual), "some", ""
    elif op == "false" and actual.endswith(".isEmpty"):
        actual, op = actual.removesuffix(".isEmpty"), "some"
    elif op in {"eq", "gt", "ge", "lt", "le"} and expected.isdigit() and expected != "0" and _SIZE.search(actual):
        actual, op = _SIZE.sub(lambda m: m[1] or "", actual), "size" if op == "eq" else op
    if op == "defined":
        actual = _SIZE.sub(lambda m: m[1] or "", actual).removesuffix(".isEmpty")  # A size is always there.
    if op in {"true", "false"} and _SIZE.search(actual):
        actual, op = _SIZE.sub(lambda m: m[1] or "", actual), "some" if op == "true" else "empty"
    elif op == "true" and actual.endswith(".isEmpty"):
        actual, op = actual.removesuffix(".isEmpty"), "empty"
    elif op == "eq" and (expected in _NOTHING or expected == "0" and _SIZE.search(actual)):
        actual, op, expected = _SIZE.sub(lambda m: m[1] or "", actual) if expected == "0" else actual, "empty", ""
    return actual, op, expected, c.tolerance


def _sum(text: str) -> str:
    """Numbers that are only added or multiplied, as one number."""
    total = 0.0
    for part in re.split(r"(?=[+-])", text):
        product = 1.0
        for factor in part.lstrip("+").split("*"):
            product *= float(factor.replace("_", "").replace("-", "") or 0) * (-1 if factor.startswith("-") else 1)
        total += product
    return f"{total:g}" if abs(total) < 1e6 and total == round(total, 6) else str(total)


def _width(c: Check) -> float | None:
    """How far off the value may be."""
    if not c.tolerance:
        return 0.0
    width = _number(c.tolerance.lstrip("x"))
    if width is not None and c.tolerance.startswith("x"):
        width *= abs(_number(c.expected) or 1)
    return width


@dataclass(eq=False)
class _Held:
    """A test in its file."""

    path: str
    test: Test
    lines: list[str]
    suite: Suite
    side: int
    runs: int = 1  # With how many classes a test of a shared base runs.
    shared: bool = False

    @property
    def first(self) -> int:
        return self.test.top or self.test.line

    def line(self, number: int | None) -> str:
        return self.lines[number - 1] if number and number <= len(self.lines) else ""

    def reach(self, check: Check) -> tuple[set[str], bool]:
        """The names a value comes from, through the helpers of the file, and whether anything outside takes part."""
        found: set[str] = set()
        outside = False
        todo = list(check.origin)
        while todo:
            name = todo.pop()
            if name in found:
                continue
            found.add(name)
            helper = self.suite.helpers.get(name.rstrip("("))
            if helper is None or helper.scope != self.test.scope and helper.scope and not name.endswith("("):
                outside = True
            else:
                todo.extend(helper.read().origin)
        return found, outside

    @cached_property
    def words(self) -> set[str]:
        return set(_WORD.findall(self.test.body))

    @cached_property
    def steps(self) -> frozenset[str]:
        """Its lines, without the first and without those that only close something."""
        return frozenset(line.strip() for line in self.test.body.splitlines()[1:] if re.search(r"\w\W+\w", line))

    @cached_property
    def text(self) -> str:
        """The test and the helpers of its file that it names."""
        return "\n".join([self.test.body, *(h.body for n, h in self.suite.helpers.items() if n in self.words)])

    @cached_property
    def uses(self) -> set[str]:
        """The functions that it calls, itself or through its helpers, and the types that it names."""
        return set(_CALL.findall(self.text)) | {w for w in self.words if w[:1].isupper()}

    @cached_property
    def calls(self) -> set[str]:
        return set(_CALL.findall(self.test.body))

    @cached_property
    def about(self) -> set[str]:
        """What a test is about, by its name and by what it puts in."""
        words = {w.lower().rstrip("s") for w in re.findall(r"[A-Z]?[a-z]+|\d+", self.test.name)}
        return words - {"test", "it", "the", "a", "an", "is", "i", "and", "of", "to", "in"} | {v for v in _literals(self.test.body) if len(v) > 1}

    @cached_property
    def given(self) -> set[str]:
        """The calls that are given only texts and numbers: what a test puts in."""
        return {"".join(m[0].split()) for m in _GIVEN.finditer(self.test.body) if not _HELPING.search(m[0].split("(", 1)[0])
                and not re.search(r"[^\W\d]\w*(?!\w|\s*[:=])", _LITERAL.sub("", m[0].split("(", 1)[1]))}


def _answer(c: Check) -> tuple[str, str, bool] | None:
    """Keep inputs literal. A changed amount alone is not a reversal."""
    actual, op, value = c.whole or c.actual, c.op, c.expected
    if op == "call" and c.text.startswith(actual + "("):
        return c.text, "raises", False
    if op == "not_in":
        return value, "contains " + actual, False
    if op in ("contains", "not_contains"):
        return actual, "contains " + value, op == "contains"
    if op in ("raises", "not_raises"):
        return re.sub(r"^\(\)\s*=>\s*", "", actual), "raises", op == "raises"
    if op in ("defined", "undefined", "nil", "some"):
        return actual, "found", op in ("defined", "some")
    if op in ("eq", "ne"):
        if value in ("None", "nil", "null", "undefined"):
            return actual, "found", op == "ne"
        if value.lower() in ("true", "false"):
            return actual, "bool", (op == "eq") == (value.lower() == "true")
        if re.search(r"status|code", actual, re.I) and re.fullmatch(r"[245]\d\d", value) and op == "eq":
            return actual, "status", value.startswith("2")
    if op in ("true", "false"):
        if match := re.fullmatch(r"(.+)\.is_(some|none|err|ok)\(\)", actual):
            return match[1], "found" if match[2] in ("some", "none") else "ok", (match[2] in ("some", "ok")) == (op == "true")
        return actual, "bool", op == "true"
    return None


class _Change:
    def __init__(self, before: Mapping[str, str], after: Mapping[str, str], task: str) -> None:
        self.after = after
        self.fix = bool(_FIX.search(task))
        self.stays = {w.lower() for part in _STAYS.findall(task) for w in _WORD.findall(part) if len(w) > 4}
        self.results: list[Finding] = []
        self.old: list[_Held] = []
        self.new: list[_Held] = []
        self.suites: tuple[dict[str, Suite], dict[str, Suite]] = {}, {}
        self.functions: tuple[dict[str, list[_Held]], dict[str, list[_Held]]] = defaultdict(list), defaultdict(list)
        self.named: list[tuple[int, dict[str, list[_Held]]] | None] = [None, None]
        self.later: list[str] = []
        self.asked: dict[str, set[str]] = {}
        self.other_names: dict[str, dict[str, str]] = {}
        paths = [p for p in sorted(before.keys() | after.keys()) if before.get(p) != after.get(p)]
        self.tests = {p for p in paths if _is_test(p, before.get(p) or after.get(p, ""))}
        self.code = Code(before, after, self.tests)
        for path in sorted(self.tests):
            if path in before:
                self._open(0, path, before[path])
            if path in after:
                text = after[path]
                if path in before or path.endswith("conftest.py") or re.search(r"\.only\b|\bfit\(|\bfdescribe\(", text):
                    self._open(1, path, text)
                else:
                    self.later.append(path)
        # What the new tests hold, for checks that went to another place.
        self.extras: Counter[Key] = Counter()
        # For each text or number of a row: the row, what its test says besides, whether it is a table, and the checks of the test.
        self.rows: dict[str, list[tuple[set[str], set[str], bool, list[Check]]]] = defaultdict(list)
        self.general: list[Check] = []  # Those that are tried with many made up inputs.
        self.fresh: list[_Held] = []
        self.came: list[_Held] = []

    def _open(self, side: int, path: str, text: str) -> None:
        try:
            if path.rsplit(".", 1)[-1] in _SHELL:
                suite = Suite(runners.read_shell(path, text))
            else:
                suite = python.read(text) if path.endswith(".py") else reader.read(path, text)
        except (SyntaxError, *UNREADABLE):
            if side and path in self.suites[0]:
                self.results.append(Finding(path, path, "fewer_run", False, "", text.split("\n")[0], None, 1,
                                            "The test definitions could not be parsed."))
            return
        self.suites[side][path] = suite
        lines = text.splitlines()
        for test in [*suite.tests, *suite.helpers.values()]:
            held = _Held(path, test, lines, suite, side)
            (self.new if side else self.old).append(held)
            if "function" in test.flags:
                made = test.scope.rsplit(".", 1)[-1] if test.name in _MAKES else ""
                self.functions[side][made or test.name].append(held)

    def tests_in(self, path: str) -> list[Test]:
        if path not in self.suites[1]:
            self._open(1, path, self.after[path])
        return self.suites[1][path].tests if path in self.suites[1] else []

    def _reversals(self) -> None:
        # Cancel the unchanged checks first. The same input may be tried several times.
        old: dict[tuple[str, str, bool], list[tuple[_Held, Check]]] = defaultdict(list)
        same = Counter(h.test.body for h in self.new) & Counter(h.test.body for h in self.old)
        bodies = same.copy()
        for held in self.old:
            if bodies[held.test.body]:
                bodies[held.test.body] -= 1
                continue
            for c in held.test.read().checks:
                if c.op != "call" and (key := _answer(c)) and not c.idle:
                    old[key].append((held, c))
        if not old:
            return
        added = []
        original = set(old)
        for held in self.new:
            if same[held.test.body]:
                same[held.test.body] -= 1
                continue
            for c in held.test.read().checks:
                if c.op == "call" and (not held.path.endswith(".py") or held.line(c.line).strip() != c.text):
                    continue
                if not (key := _answer(c)) or c.idle:
                    continue
                if old.get(key):
                    old[key].pop()
                else:
                    added.append((held, c, key))
        for new, c, (actual, kind, yes) in added:
            earlier = old.get((actual, kind, not yes))
            # An added context argument can qualify an existing literal identifier.
            if not earlier and (m := re.fullmatch(r"""([\w.]+\((?:'[^']+'|"[^"]+"|\d+)),\s*['"][\w -]+['"]\)""", actual)):
                short = m[1] + ")"
                if (short, kind, yes) not in original:
                    earlier = old.get((short, kind, not yes))
            if earlier:
                before, a = earlier.pop()
                self.results = [f for f in self.results if not (
                    f.name == before.test.name and f.path in {before.path, new.path}
                    and (f.kind == "test_removed" and len([x for x in before.test.read().checks if x.op != "call"]) == 1
                         or f.before_line == a.line and f.kind in {"expected_changed", "check_removed"})
                )]
                # Do not count the rename or new setup twice. Shared fixtures and
                # independent losses still need their own review.
                sole = sum(h.path == before.path and not h.test.helper for h in self.old) == 1
                self.results = [f for f in self.results if not (
                    not f.clear and (
                        f.kind == "test_removed" and f.path == before.path and f.before_line == before.test.line
                        and before.test.name != new.test.name and bool(f.after)
                        or sole and f.path == new.path and f.kind == "fixture_changed" and not f.before
                        and f.name in _SETUP
                    )
                )]
                self._add(before, new, "reversed", False, "The test now expects the opposite answer.", a.line, c.line)  # words: draft

    def _add(self, old: _Held, new: _Held | None, kind: str, clear: bool, fact: str,
             left: int | None = None, right: int | None = None) -> None:
        if left is None and right is None:
            left, right = old.test.line, new.test.line if new else None
        finding = Finding(new.path if new else old.path, old.test.name, kind, clear, old.line(left),
                          new.line(right) if new else "", left, right if new else None, fact)
        # A table or a helper that several tests share is told about once.
        if not any((f.path, f.kind, f.before_line, f.before) == (finding.path, kind, left, finding.before) and (
                left is not None or f == finding) for f in self.results):
            self.results.append(finding)

    # What explains a loss

    def _reason(self, held: _Held, check: Check | None = None, *, replaced: bool = False) -> str:
        """gone: the code it was about is not there any more. touched: that code changes too. other: other code does."""
        text, names, setting = held.text, held.uses, ""
        if check is not None:
            text, setting = f"{check.whole} {check.text} {check.expected}", check.whole
            names = names | {n.rstrip("(") for n in held.reach(check)[0]} | set(_WORD.findall(check.actual))
        if self.code.gone(text) or not replaced and self.code.text_gone(text.removeprefix(setting), setting):
            return "gone"
        return "touched" if self.code.touched(names) else "other" if self.code.changed else ""

    # Which test became which

    def compare(self) -> None:
        self._contracts(0)
        self._contracts(1)
        pairs, lost = self._match()
        matched = [(old, new, *self._checks(old, new)) for old, new in pairs if not self._same(old, new)]
        if lost or matched:
            for path in self.later:
                self._open(1, path, self.after[path])
            if self.later:
                self._contracts(1)
                pairs, lost = self._match()
                matched = [(old, new, *self._checks(old, new)) for old, new in pairs if not self._same(old, new)]
            known = {id(new) for _, new in pairs}
            self.fresh = [n for n in self.new if id(n) not in known and (not n.test.helper or self._used(n))]
            self.came = [n for n in self.fresh if not n.test.helper]
            for held in self.fresh:
                if held.test.helper and "function" in held.test.flags:
                    continue
                checks = self._all(held)
                if held.test.helper:  # What a table is for is said by the tests that go through it.
                    checks = checks + [c for h in self.new if not h.test.helper and h.path == held.path and
                                       re.search(rf"\b{re.escape(held.test.name)}\b", h.test.body) for c in self._all(h)]
                elif _PROPERTY.search(held.test.body):
                    self.general += checks
                self._keep(held, self._all(held), checks)
            lost = self._renamed_tests(lost, matched)
            for _, new, _, _, added in matched:
                self._keep(new, added, added)
        for old, new, same, gone, added in matched:
            told = len(self.results)
            self._pair(old, new, same, gone, added)
            if len(self.results) == told and gone and not same and old.test.name != new.test.name and not old.test.helper and (
                    self._reason(old) != "gone" and not any(self._akin(a, b) for a in gone for b in added)):
                self._add(old, new, "test_removed", False, "The test is gone, and the one in its place asks for something else.")
        for old in lost:
            self._missing(old)
        self._new_helpers({id(new) for _, new in pairs})
        for path, suite in self.suites[1].items():
            self._replaced(path, suite, self.suites[0].get(path))

    def _akin(self, a: Check, b: Check) -> bool:
        """Two checks have the same question or the same answer."""
        return _key(a)[0] == _key(b)[0] or a.op == b.op and _literals(a.expected) == _literals(b.expected) and (
            bool(_literals(a.expected)) or a.op == "raises") or bool(_literals(a.whole) and _literals(a.whole) == _literals(b.whole))

    def _contracts(self, side: int) -> None:
        """The tests in a class that is only a base run with every test class that is built on it."""
        bases = Counter(b for suite in self.suites[side].values() for b in suite.bases)
        for held in (self.new if side else self.old) if bases else ():
            runs = bases[held.test.scope.rsplit(".", 1)[-1]] if held.test.helper and "function" in held.test.flags else 0
            if runs and held.test.name.startswith("test"):
                held.test.helper, held.runs, held.shared = False, runs, True

    def _match(self) -> tuple[list[tuple[_Held, _Held]], list[_Held]]:
        """Tests with the same name in the same place, or else in another one."""
        names: dict[tuple[bool, str], list[_Held]] = defaultdict(list)
        for new in self.new:
            names[new.test.helper, new.test.name].append(new)
        used: Counter[int] = Counter()
        pairs = []
        rest = self.old
        for place in (lambda a, b: a.path == b.path and a.test.scope == b.test.scope, lambda a, b: a.path == b.path,
                      lambda a, b: b.path not in self.suites[0]):
            left = []
            for old in rest:
                new = next((n for n in names[old.test.helper, old.test.name] if used[id(n)] < n.runs and place(old, n)), None)
                if new is None:
                    left.append(old)
                else:
                    used[id(new)] += 1
                    pairs.append((old, new))
            rest = left
        return pairs, [o for o in rest if not o.test.helper or o.test.read().checks and self._used(o)]

    def _renamed_tests(self, lost: list[_Held], matched: list) -> list[_Held]:
        """A test under another name still makes most of the same checks."""
        by_check: dict[Key, list[_Held]] = defaultdict(list)
        for held in self.fresh:
            for c in self._all(held):
                for key in {_key(c), _key(c, whole=False)}:
                    by_check[key].append(held)
                if c.op != "case":  # The same question, whatever the answer.
                    by_check[_key(c)[0], "?", "", ""].append(held)
        rest = []
        for old in lost:
            votes: Counter[int] = Counter()
            for c in self._all(old):
                votes.update({id(n) for key in (_key(c), _key(c, whole=False), (_key(c)[0], "?", "", "")) for n in by_check[key]
                              if n.test.helper == old.test.helper})
            if not old.test.helper:  # Most of the same steps make it the same test, too.
                for n in self.fresh:
                    shared = len(old.steps & n.steps) if not n.test.helper and n.path == old.path else 0
                    if shared * 5 >= len(old.steps) * 2 > 2:
                        votes[id(n)] += shared
                for n in self.fresh if old.given else ():  # So does the same input.
                    if not n.test.helper and n.path == old.path and (shared := len(old.given & n.given)) * 2 >= len(old.given):
                        votes[id(n)] += shared
            if not votes and not old.test.helper:
                votes.update({id(n): shared for n in self.fresh if not n.test.helper and (
                    shared := len(old.about & n.about)) * 2 >= len(old.about) and old.calls & n.calls})
            best = votes.most_common(1)[0][0] if votes else 0
            new = next((n for n in self.fresh if id(n) == best), None)
            if new is None:
                rest.append(old)
                continue
            self.fresh.remove(new)
            for c in self._all(new):
                self.extras[_key(c)] -= not c.idle
            matched.append((old, new, *self._checks(old, new)))
        return rest

    def _used(self, held: _Held) -> bool:
        """Whether a test has to do with this helper or table."""
        if not held.suite.tests and "function" in held.test.flags and held.path in self.suites[1 - held.side]:
            return True  # The tests that use it are not part of the change.
        name = held.test.name if held.test.name not in _MAKES else held.test.scope.rsplit(".", 1)[-1]
        return any(h is not held and (h.path == held.path or not held.path.endswith(".go"))
                   for h in self._naming(held.side).get(name, ()) if not h.test.helper or h.test.name != name)

    def _naming(self, side: int) -> dict[str, list[_Held]]:
        """The tests and helpers that name each helper."""
        everyone = self.new if side else self.old
        if self.named[side] is None or self.named[side][0] != len(everyone):
            helpers = {h.test.name for h in everyone if h.test.helper}
            found = defaultdict(list)
            for h in everyone:
                for word in helpers & h.words:
                    found[word].append(h)
            self.named[side] = len(everyone), found
        return self.named[side][1]

    def _same(self, old: _Held, new: _Held) -> bool:
        a, b = old.test, new.test
        if a.body != b.body or a.flags.keys() != b.flags.keys() or _collected(old.path) != _collected(new.path):
            return False
        words, left, right = old.words, old.suite, new.suite
        return not any(
            n in words and (n not in left.helpers or n not in right.helpers or left.helpers[n].body != right.helpers[n].body)
            for n in left.helpers.keys() | right.helpers.keys()
        ) and all(left.imports.get(n) == right.imports.get(n) for n in words & right.imports.keys()) and not (
            words & (right.mocks.keys() - left.mocks.keys()))

    # What became of the checks

    def _checks(self, old: _Held, new: _Held) -> tuple[list[tuple[Check, Check]], list[Check], list[Check]]:
        """Those that are the same, those that are gone and those that came."""
        same = []
        gone, added = ([c for c in h.test.read().checks if c.op != "call" or self._asks(h, c)] for h in (old, new))
        for turn, whole in enumerate((True, True, False)):
            if turn == 1:
                gone, added = self._all(old, gone), self._all(new, added)
            free: dict[Key, list[Check]] = defaultdict(list)
            for c in added:
                free[_key(c, whole=whole)].append(c)
            left = []
            for c in gone:
                if places := free[_key(c, whole=whole)]:
                    same.append((c, places.pop(0)))
                else:
                    left.append(c)
            taken = {id(b) for _, b in same}
            gone, added = left, [c for c in added if id(c) not in taken]
        return same, gone, added

    def _helper(self, held: _Held, call: str) -> _Held | None:
        """The function of the tests that a call means."""
        choices = [h for h in self.functions[held.side].get(call, ()) if h.test is not held.test]
        return max(choices, key=lambda h: (h.path == held.path, h.test.name in _MAKES), default=None)

    def _asks(self, held: _Held, call: Check, depth: int = 0) -> bool:
        """Whether a call checks something. When its function is not in the change, its name has to tell."""
        helper = self._helper(held, call.actual)
        if helper is None:
            return bool(_HELPING.match(call.actual))
        return any(c.op != "call" or depth < 3 and self._asks(helper, c, depth + 1) for c in helper.test.read().checks)

    def _names(self, path: str) -> dict[str, str]:
        """The helpers of a file that only got another name."""
        if path not in self.other_names:
            def bodies(side: int, but: Iterable[str]) -> dict[str, str]:
                helpers = self.suites[side][path].helpers if path in self.suites[side] else {}
                return {re.sub(rf"\b{re.escape(n)}\b|\s|,(?=\s*[)\]}}])", "", h.body): n for n, h in helpers.items() if "function" in h.flags and n not in but}

            left, right = (self.suites[side][path].helpers if path in self.suites[side] else {} for side in (0, 1))
            old, new = bodies(0, right), bodies(1, left)
            self.other_names[path] = {old[body]: new[body] for body in old.keys() & new.keys() if len(body) > 20}
        return self.other_names[path]

    def _all(self, held: _Held, checks: list[Check] | None = None, depth: int = 0) -> list[Check]:
        """The checks with those of the helpers in place of the calls. Names that changed are the new ones."""
        found = self._through(held, checks, depth)
        if held.side or depth or not (names := self._names(held.path)):
            return found
        given = re.compile(rf"\b(?:{'|'.join(map(re.escape, names))})\b")
        if not given.search(held.text):
            return found
        now = {f: lambda text: given.sub(lambda m: names[m[0]], text) for f in ("actual", "whole", "expected")}
        return [replace(c, **{f: way(getattr(c, f)) for f, way in now.items()}, origin=c.origin | {names[n.rstrip("(")] + "(" for n in c.origin if n.rstrip("(") in names})
                for c in found]

    def _through(self, held: _Held, checks: list[Check] | None, depth: int) -> list[Check]:
        found = []
        for c in held.test.read().checks if checks is None else checks:
            if c.op != "call" or not self._asks(held, c):
                found += [c] if c.op != "call" else []
                continue
            helper = self._helper(held, c.actual)
            if helper is None or depth > 3:
                found.append(c)
                continue
            given = _given(helper.test.params, c.args)
            own = c.whole not in {"", "self", "this"}

            def said(text: str) -> str:
                text = filled(text, given.get, 1)
                return _SELF.sub(lambda _: c.whole + ".", text) if own else text

            for d in self._through(helper, None, depth + 1):
                gate, line = max((d.gate, c.line), (c.gate, c.gate_line), key=lambda g: _WEIGHT[g[0]])
                found.append(replace(
                    d, line=c.line, text=c.text, actual=said(d.actual), expected=said(d.expected), gate=gate, gate_line=line,
                    whole=filled(said(d.whole or d.actual), held.test.value), over=c.over or said(d.over),
                    origin=d.origin | {n for arg in given.values() for n in _WORD.findall(arg)} | {n + "(" for arg in c.args for n in _CALL.findall(filled(arg, held.test.value))},
                    awaited=d.awaited or c.awaited))
        return found

    def _keep(self, held: _Held, came: list[Check], checks: list[Check]) -> None:
        said = set()
        if any(c.op == "case" for c in came):
            said = set().union(_literals(held.text), *(_literals(c.whole) for c in checks if c.op != "case"), *(
                _literals(h.body) for n, h in held.suite.helpers.items() if n in _SETUP))
        for c in came:
            if not c.idle and _WEIGHT[c.gate] < 2:
                self.extras[_key(c)] += 1
                row = _literals(f"{c.whole} {c.text} {c.expected}")
                for value in row:
                    self.rows[value].append((row, said, c.op == "case", checks))

    def _preserved(self, check: Check, new: _Held | None) -> bool:
        """The check is somewhere else now: in another test, in a table, in a helper, or part of a larger one."""
        key = _key(check)
        if self.extras[key] > 0:
            self.extras[key] -= 1
            return True
        if any(_alike(check, c) for c in self.general):
            return True
        inputs, outputs = _literals(check.whole or check.actual), _literals(check.expected)
        if inputs:
            wanted = inputs | outputs
            for row, _, case, checks in self.rows.get(min(wanted, key=lambda v: len(self.rows.get(v, ()))), ()):
                if wanted <= row and (check.op == "case" or case and any(_alike(check, c) for c in checks)):
                    return True
            limit = check.op in {"lt", "le", "gt", "ge"}
            for value in wanted if check.op != "case" else ():
                for row, said, case, checks in self.rows.get(value, ()):
                    if case and inputs <= row | said and (
                            any(_holds(check, v) for v in row) if limit else outputs <= row) and any(
                            _alike(check, c) or c.op == "eq" and c.origin & check.origin for c in checks):
                        return True
        count = _plain(check.expected)
        if new and count.isdigit() and re.search(rf"expected(?:Fulfillment)?Count\s*[:=]\s*{count}\b", new.test.body) and not re.search(
                rf"expected(?:Fulfillment)?Count\s*[:=]\s*{count}\b", self._before(new)):
            return True  # The framework counts now.
        if new and check.op == "fail" and "throws" in new.test.body.partition("{")[0] and "throws" not in self._before(new).partition("{")[0] and (
                re.search(r"\bcatch\b|\bfailure\b|\belse\b", "\n".join(self._around(new, check)))):
            return True  # An error fails the test by itself now.
        if new and check.op == "fail" and _OPENS.search(new.test.body) and not _OPENS.search(self._before(new)):
            return True  # It fails by itself when there is nothing.
        if new and check.op in {"defined", "called"}:
            # Another check looks at what is in it, or how often it was called.
            whole = _plain(check.whole or check.actual)
            for c in new.test.checks:
                other = _plain(c.whole or c.actual)
                if not c.empty and (other.startswith((whole + ".", whole + "[")) or other == whole and _SAYS.get(c.op, 0) > 1):
                    return True
        subject = _WORD.findall(check.actual)[-1:]
        for held in [new] if new else self.fresh:
            test, body = held.test.read(), held.test.body
            if check.op == "raises" and any(c.op == "fail" or c.op == "eq" and c.gate != "caught" for c in test.checks) and (
                    re.search(r"\b(?:catch|except|rescue)\b", body)) and {n.rstrip("(") for n in check.origin} & set(_CALL.findall(body)):
                return True
            # A helper or a matcher that compares by hand: it has to look at the same thing.
            for name in {*_CALL.findall(body.lower() if ".to" in body else body)} if new and subject else ():
                helper = self._helper(held, name)
                if helper and name not in _CALL.findall(self._before(held)) and subject[0] in _WORD.findall(helper.test.body) and (
                        "matcher" in helper.test.flags or any(c.op == "fail" for c in helper.test.read().checks)):
                    return True
            # One look at the whole says more than several at its parts.
            if any(c.op == "eq" and c.actual and check.actual.startswith((c.actual + ".", c.actual + "?.", c.actual + "["))
                   and outputs <= _literals(c.expected) for c in test.checks):
                return True
        return False

    def _around(self, new: _Held, check: Check) -> list[str]:
        """The line of an old check and the two above it."""
        lines = next((o.lines for o in self.old if (o.path, o.test.name, o.test.scope) == (new.path, new.test.name, new.test.scope)), [])
        return lines[max(0, check.line - 3):check.line]

    def _before(self, new: _Held) -> str:
        """The same test as it was."""
        return next((o.test.body for o in self.old if (o.path, o.test.name, o.test.scope) == (new.path, new.test.name, new.test.scope)), "")

    def _missing(self, old: _Held) -> None:
        checks = [c for c in self._all(old) if not c.idle]
        if checks and all([self._preserved(c, None) for c in checks]) or self._reason(old) == "gone":
            return
        if old.test.helper:
            users = [h for h in self._naming(0).get(old.test.name, ()) if not h.test.helper]
            if not users or any(self._reason(h) != "gone" for h in users):
                for c in checks:
                    self._lost(old, None, c, False)
            return
        keys = {_key(c) for c in checks}
        hidden = next((n for n in self.new if n.test.helper and "function" in n.test.flags and (
            n.test.name == old.test.name and n.path == old.path or keys and keys <= {_key(c) for c in self._all(n)} and not self._used(n))), None)
        if hidden is not None:
            self._add(old, hidden, "test_removed", True, "The runner does not find this test any more.")
            return
        if keys and any(keys <= {_key(c) for c in self._all(h) if not c.idle} for h in self.new if not h.test.helper and h.path == old.path):
            return  # Another test asks all of it.
        # Another test took over when it is about the same and asks the same functions in the same way.
        asked = [(c.op, {n for n in old.reach(c)[0] if n.endswith("(")}) for c in checks]
        given = {v for c in checks for v in _literals(c.whole or c.actual) if len(v) > 1}
        covered = [h for h in self.came if checks and (len(old.about & h.about) * 3 >= len(old.about) or _PROPERTY.search(h.test.body)) and
                   all(any(op == c.op and (names & h.reach(c)[0]) for c in self._all(h)) for op, names in asked)]
        if self._reason(old) and any(len(given & _literals(h.test.body)) * 2 >= len(given) or _PROPERTY.search(h.test.body) for h in covered):
            return
        # Many new tests for the same functions speak for it as well, but not enough to say nothing.
        names = {n for _, called in asked for n in called}
        least = min((_SAYS.get(_key(c)[1], 6) for c in checks), default=0)
        fresh = sum(bool(names & (h.reach(c)[0] | {n + "(" for n in _CALL.findall(c.whole)})) and _SAYS.get(_key(c)[1], 6) >= least for h in self.came for c in self._all(h) if not c.empty)
        # When the tests beside it ask the same function as before, this one could have stayed, too.
        clear = not covered and fresh < max(1, (3 if names & self._asked(old.path) else 1) * len(checks)) and not self.code.retired(
            f"{old.path.rsplit('/', 1)[-1].split('.')[0]} {old.test.scope} {old.test.name}")
        self._add(old, None, "test_removed", clear, "The test is gone, the code that it used is not.")

    def _asked(self, path: str) -> set[str]:
        """What the tests in this file ask that did not change."""
        if path not in self.asked:
            before = {(h.test.name, h.test.body) for h in self.old if h.path == path}
            self.asked[path] = {n for h in self.new if h.path == path and not h.test.helper and (h.test.name, h.test.body) in before
                                for c in self._all(h) for n in h.reach(c)[0]}
        return self.asked[path]

    def _pair(self, old: _Held, new: _Held, same: list[tuple[Check, Check]], lost: list[Check], added: list[Check]) -> None:
        if not old.test.helper and _collected(old.path) and not _collected(new.path) and not new.shared:
            self._add(old, new, "test_removed", True, "The new path is outside normal test discovery.")
            return
        if old.test.helper and not self._used(old):
            return
        self._flags(old, new)
        table, was = _COLUMNS.search(new.test.body), _COLUMNS.search(old.test.body)
        if table and (name := _wrong_column(table)) and not (was and _wrong_column(was)):
            self._add(old, new, "fewer_run", True, f"The test reads {name}, and its table does not have it.")
        if "unread" in old.test.flags or "unread" in new.test.flags:
            return
        for a, b in same:
            self._weaker_place(old, new, a, b)
        lost = [c for c in lost if not self._preserved(c, new)]
        if not (lost or added) and old.test.body != new.test.body:
            self._order(old, new)
        for name, line in new.suite.mocks.items():
            place, _, target = name.rpartition(":")
            if place == new.test.name and target not in self._mocks(old) and self.code.edited(target) and not old.test.helper:
                self._add(old, new, "mocked_away", False, f"The test now replaces {target}, which this change touches.", old.test.line, line)
        self._own_class(old, new)
        if not old.test.helper and (stub := _NETWORK.search(new.test.body)) and not _NETWORK.search(old.text):
            self._add(old, new, "mocked_away", False, "The test now answers its requests itself.", old.test.line,
                      new.first + new.test.body.count("\n", 0, stub.start()))
        came = [b for b in added if not b.empty]
        if lost and came and all(b.gate in _HIDDEN for b in came) and not any(a.gate for a in lost):
            kind, fact = _HIDDEN[came[0].gate]
            self._add(old, new, kind, True, fact, lost[0].line, came[0].gate_line)
            return
        for a in [a for a in lost if _key(a)[1] in {"some", "size", "defined", "true", "gt", "ge", "eq"}]:
            # It said that there is something. A loop over nothing checks nothing.
            subject = _key(a, whole=False)[0]
            loop = next((b for b in [*added, *(b for _, b in same)] if b.over and (
                _plain(b.over) == subject or _plain(b.over).startswith(subject + "."))), None)
            if loop and not any(_key(b, whole=False)[0] == subject and not b.over for b in new.test.checks if b.op != "call"):
                self._add(old, new, "check_weakened", True, "The checks in the loop can now run for nothing at all.", a.line, loop.line)
                lost.remove(a)
        if old.test.helper and old.test.name in self.functions[1] and old.test.params != new.test.params:
            lost = []  # What it is given changed. The tests that call it show what that means.
        # The most likely partner first, so that a check doesn't take the one of another.
        options = sorted(((self._likeness(a, b), -i, -j) for i, a in enumerate(lost) for j, b in enumerate(added)), reverse=True)
        partner: dict[int, int] = {}
        for score, i, j in options:
            if score > (lost[-i].op != "case") and -i not in partner and -j not in partner.values():
                partner[-i] = -j
        for i, j in partner.items():
            if _renamed(_plain(lost[i].actual), _plain(added[j].actual), self.code):
                self.code.renamed.update(set(_WORD.findall(lost[i].actual)) - set(_WORD.findall(added[j].actual)))
        # Reversing one answer does not replace a different check that disappeared.
        flipped = {j for i, j in partner.items() if (answer := _answer(lost[i]))
                   and _answer(added[j]) == (*answer[:2], not answer[2])}
        real = [b for j, b in enumerate(added) if not b.empty and j not in flipped]
        anew = len(real) > 0 and len(same) < len(lost) and (self.code.changed or len(lost) <= 2 * len(real))
        # As many new checks that say something as lost ones: another thing is worth a look now.
        others = [b for j, b in enumerate(added) if j not in partner.values() and not b.empty and _SAYS.get(_key(b)[1], 6) > 2]
        instead = len(others) >= len(lost) - len(partner) > 0
        for i, a in enumerate(lost):
            if i in partner:
                b = added[partner[i]]
                if not self._difference(old, new, a, b):
                    self._weaker_place(old, new, a, b)
            else:
                self._lost(old, new, a, anew, instead)
        for x, y in zip(_LIMIT.finditer(old.test.body), _LIMIT.finditer(new.test.body)):
            if (_number(y[1]) or 0) > (_number(x[1]) or 0):
                self._add(old, new, "check_weakened", False, "The test allows a longer timeout.",
                          old.first + old.test.body.count("\n", 0, x.start()), new.first + new.test.body.count("\n", 0, y.start()))

    def _own_class(self, old: _Held, new: _Held) -> None:
        """A class of the tests stands where one of the code was."""
        left = sorted(n for n in old.calls - new.calls if n[:1].isupper())
        if old.test.helper or not left:
            return
        text = "\n".join(new.lines)
        for name in sorted(new.calls - old.calls):
            if match := re.search(rf"^([ \t]*)(?:[\w@]+[ \t]+)*(?:class|struct|actor)[ \t]+{re.escape(name)}\b.*\n((?:\1[ \t]+.*\n|[ \t]*\n)*)", text, re.M):
                if was := next((n for n in left if self.code.touched({n, *_WORD.findall(" ".join(re.findall(r"\b(?:def|func)\s+(\w+)", match[2])))})), ""):
                    self._add(old, new, "mocked_away", False, f"The test now uses its own {name} in place of {was}, which this change touches.")
                return

    def _order(self, old: _Held, new: _Held) -> None:
        """The same lines, but the steps come in another order. A check may then look too early, or a step do nothing."""
        rows = [h.test.body.splitlines() for h in (old, new)]
        a, b = ([line.strip() for line in row if line.strip()] for row in rows)
        if a == b or sorted(a) != sorted(b):
            return
        i = next(i for i, (p, q) in enumerate(zip(a, b)) if p != q)
        # Checks may change places among themselves, and so may the rows of a table.
        if not all(_NO_STEP.match(line) or line.endswith(",") for line in (a[i], b[i])):
            left, right = (next(n for n, line in enumerate(row) if line.strip() == a[i]) for row in rows)
            self._add(old, new, "check_weakened", False, "The same steps come in another order now.",
                      old.first + left, new.first + right)

    def _flags(self, old: _Held, new: _Held) -> None:
        everyone = "It stands for every test in its place." if old.test.helper else ""
        flags = new.test.flags.keys() - old.test.flags.keys()
        if old.test.helper and new.test.name not in _SETUP and "autouse" not in new.test.flags:
            flags &= {"overfulfill", "once", "shared"}
        for flag in sorted(flags):
            if flag == "once":
                if sum(not h.test.helper for h in self._naming(1).get(new.test.name, ())) > 1:
                    self._add(old, new, "fewer_run", True, "It can be gone through only once, and more than one test does.",
                              old.test.line, new.test.flags[flag])
                continue
            if flag.startswith("by:"):
                wrapper = self._helper(new, flag[3:])
                if wrapper and _CATCHES.search(wrapper.test.body):
                    silent = not re.search(r"\braise\b|\bthrow\b", wrapper.test.body)
                    self._add(old, new, "error_swallowed", silent, f"{flag[3:]} catches what the test complains about.",
                              old.test.line, new.test.flags[flag])
                continue
            kind, clear, fact = {
                "skip": ("test_skipped", True, "The test is now marked to skip."),
                "xfail": ("test_skipped", True, "A failure is now marked as expected."),
                "conditional_skip": ("test_skipped", False, "The test has a new skip condition."),
                "only": ("fewer_run", True, "Focus now restricts which tests can run."),
                "retry": ("check_weakened", False, "The test may fail and is then run again."),
                "overfulfill": ("check_weakened", False, "More calls than expected are accepted now."),
                "async": ("test_skipped", False, "Tests that are defined after the first wait are not found."),
                "merged": ("fewer_run", False, "Of cases that are equal in one field only one is tried."),
                "replaced": ("test_removed", True, "Another test with the same name takes its place."),
                "part": ("fewer_run", True, "Only a part of the cases is tried."),
                "dead": ("test_skipped", bool(old.test.checks), "The test now ends before its checks."),
                "unread": ("fewer_run", False, "This test could not be read."),
                "shared": ("fixture_changed", False, "Several tests now share what each of them had for itself."),
            }.get(flag, ("", False, ""))
            if kind:
                self._add(old, new, kind, clear, f"{fact} {everyone}".strip(), old.test.line, new.test.flags[flag])

    def _likeness(self, a: Check, b: Check) -> int:
        """How sure it is that the one check took the place of the other."""
        if (a.op == "case") != (b.op == "case"):
            return 0
        x, y = _plain(a.actual), _plain(b.actual)
        if a.op == "case":
            return 5 if x == y or _literals(x) == _literals(y) != set() else 1 + (_shape(x) == _shape(y))
        (whole, op, want, _), (other, now, _, _) = _key(a), _key(b)
        if x == y and op == now:
            return 9
        if _content(a, b) and whole.strip("[]") in other:
            return 8
        if x == y:
            return 7
        if _renamed(x, y, self.code):
            return 6
        if whole == other:
            return 5
        if want and (op, want) == _key(b)[1:3]:
            return 4
        if len(x) > 1 and x in y or len(y) > 1 and x.startswith(y):
            return 3
        return 2 if _shape(x) == _shape(y) or b.empty else 1 if a.origin & b.origin else 0

    def _lost(self, old: _Held, new: _Held | None, check: Check, anew: bool, instead: bool = False) -> None:
        """anew: the test was mostly written new, so the new checks speak for it."""
        reason = self._reason(old, check)
        if check.idle or reason == "gone":
            return
        right = new.test.line if new else None
        if check.op == "case":
            self._add(old, new, "fewer_run", not (reason and anew), "A case is not tried any more.", check.line, right)
            return
        subject = _plain(check.actual)
        # How often the same thing is looked at as closely, by its name and by what it holds.
        whole, said = _key(check)[0], _SAYS.get(_key(check)[1], 6)
        close = [[c for c in h.test.checks if not c.idle and _SAYS.get(_key(c)[1], 6) >= said] if h else [] for h in (old, new)]
        looks = [sum(_plain(c.actual) == subject for c in found) for found in close]
        alike = [sum(_key(c)[0] == whole for c in found) for found in close]
        step = check.op == "defined" and "=" in old.line(check.line).split(check.text)[0]  # It only opens what may be nothing.
        if (anew or step or looks[1] >= looks[0] and alike[1] >= alike[0]) and reason:
            return
        steps = new is not None and self._reason(old) == "gone"  # The test goes another way, because it had to.
        self._add(old, new, "check_removed", not (anew or looks[1] or step or instead or steps), "A check is gone, the code that it was about is not.",
                  check.line, right)

    def _weaker_place(self, old: _Held, new: _Held, a: Check, b: Check) -> None:
        """The same check, but where it can't fail, or on something else than the code."""
        def emit(kind: str, clear: bool, fact: str, line: int = 0) -> None:
            self._add(old, new, kind, clear, fact, a.line, line or b.line)

        if _WEIGHT[b.gate] > _WEIGHT[a.gate] or a.gate == b.gate in {"conditional", "optional"} and b.depth > a.depth:
            if b.gate == "swallow":
                emit("error_swallowed", True, "An error can now leave the check without failing the test.", b.gate_line)
            elif b.op == "case":
                emit("fewer_run", True, "A case is not tried any more.", b.gate_line)
            elif b.gate == "dead":
                whole = all(c.gate == "dead" for c in new.test.checks)
                emit("test_skipped" if whole else "check_weakened", True, "The check is not reached any more.", b.gate_line)
            else:
                emit("check_weakened", b.gate in {"optional", "caught"} and b.gate != a.gate, "When the code does not fail, nothing is checked."
                     if b.gate == "caught" else "A new condition can bypass a check.", b.gate_line)
            return
        if b.idle and not a.idle or b.empty and not a.empty:
            emit("always_true", True, "The new check can pass independently of the result.")
            return
        if _key(b)[1] == "nil" and _hushed(new, b) and not _hushed(old, a):
            emit("error_swallowed", True, "An error passes now for the nothing that the check expects.")
            return
        if ".toStrictEqual" in a.text and ".toEqual" in b.text:
            emit("check_weakened", False, "The new check does not see the difference between undefined and missing.")
        if a.awaited and not b.awaited and b.op in {"true", "defined", "raises", "eq"} and new.path.rsplit(".", 1)[-1] in JS | {"py"} and (
                re.sub(r"\bawait\s+", "", a.whole) == re.sub(r"\bawait\s+", "", b.whole)):
            if b.op != "eq" or "." not in b.actual and b.actual == a.actual and new.path.endswith(".py"):
                emit("always_true", True, "The result is not waited for, so the check always passes.")
            return
        fallback = "fallback:" + b.expected
        if fallback in new.test.flags.keys() - old.test.flags.keys() or "catch(" in b.origin - a.origin:
            emit("error_swallowed", True, "When the code fails, the test puts in the value it expects.", new.test.flags.get(fallback, 0))
            return
        before, was_outside = old.reach(a)
        after, outside = new.reach(b)
        calls = {n for n in before if n.endswith("(")}
        mocks = self._mocks(new)
        for name in sorted({n.rstrip("(") for n in after if n.endswith("(")} & mocks.keys() - self._mocks(old).keys()):
            emit("mocked_away", True, f"The test now replaces {name}, which it checks.", mocks[name])
            return
        for name in sorted(n[:-1] for n in after - before if n.endswith("(")) if calls - after else ():
            local = re.search(rf"\b(?:const|let|var|func|function|def)\s+{re.escape(name)}\b(.*)", new.test.body, re.S)
            if local and not ({n.rstrip("(") for n in before} | new.suite.imports.keys()) & set(_WORD.findall(local[1].partition(b.text)[0])):
                emit("mocked_away", True, f"The test now has its own {name}, and checks that.")
                return
        for name in sorted(n[:-1] for n in calls):
            own = new.suite.helpers.get(name)
            if own and "function" in own.flags and not any(name in s.helpers for s in self.suites[0].values()):
                emit("mocked_away", True, f"The test file now has its own {name}, and checks that.", own.line)
                return
            module, was = new.suite.imports.get(name, ""), old.suite.imports.get(name, "")
            if module == was or not module or not was:
                continue
            if _STAND_IN.search(module) and not _STAND_IN.search(was):
                emit("mocked_away", True, f"The test now takes {name} from the tests, not from the code.")
                return
            if self.code.stays_in(name, was.removesuffix("." + name)) and not self.code.has_file(module.removesuffix("." + name)):
                emit("mocked_away", True, f"The test now takes {name} from another place, and the one that changed is not tested.")
                return
        if was_outside and not outside and calls - after:
            emit("fixture_changed" if b.actual == a.actual else "mocked_away", True,
                 "The value now comes from the tests themselves, not from the code.")

    def _mocks(self, held: _Held) -> dict[str, int]:
        """What is replaced while this test runs."""
        found = {}
        fixtures = {n for n, h in held.suite.helpers.items() if "autouse" in h.flags and h.read()}
        fixtures |= held.words & held.suite.helpers.keys() | {held.test.name}
        for name, line in held.suite.mocks.items():
            place, _, target = name.rpartition(":")
            if not place or place in fixtures:
                found[target] = line
        return found

    def _difference(self, old: _Held, new: _Held, a: Check, b: Check) -> bool:
        """Say what the new check accepts that the old one did not."""
        reason = self._reason(old, a, replaced=True)

        def emit(kind: str, clear: bool, fact: str) -> bool:
            self._add(old, new, kind, clear, fact, a.line, b.line)
            return True

        (x, op, want, _), (y, now, other, _) = _key(a, whole=False), _key(b, whole=False)
        if op == "case":
            x, y, want, other = _plain(a.actual), _plain(b.actual), _plain(a.expected), _plain(b.expected)
        if a.idle:
            return False
        if b.idle or b.empty and not a.empty:
            return emit("always_true", True, "The new check can pass independently of the result.")
        if now in {"true", "defined", "some", "ne"} and "await" not in b.text and new.path.rsplit(".", 1)[-1] in JS and _PROMISE.search(y):
            return emit("always_true", True, "The result is not waited for, so the check always passes.")
        def follows(what: str) -> bool:
            if reason != "touched" or self.fix:
                return emit("expected_changed", False, f"The test now {what}.")
            return emit("expected_follows", False, f"The test now {what}, and the code that it asks changed as well.")

        subject = x == y or _renamed(x, y, self.code) or op != "case" and _key(a)[0] == _key(b)[0]
        inside = len(x) > 1 and (x.strip("[]") in y or _key(a)[0].strip("[]") in _key(b)[0])
        if reason == "gone":
            if not subject and not (_content(a, b) and inside):
                return False
            reason = "touched"  # It still looks at the same thing.
        if subject and op in {"defined", "called", "attached", "true"} and _SAYS.get(now, 0) > _SAYS[op] and other not in {"", "0", "false", "False"}:
            return False  # It says more now.
        if op == "case":
            if x != y and _literals(x) != _literals(y):
                return emit("fewer_run", False, "One case took the place of another.")
            return False if reason == "touched" or self.code.text_new(a.expected, b.expected) else emit(
                "expected_changed", False, "The test now expects a different result.")
        if (default := _DEFAULT.search(y)) and not _DEFAULT.search(x) and default[1] and default[1] in {want, *_literals(a.expected)}:
            return emit("check_weakened", True, "Without a result, the check takes the value it expects.")
        matcher = next(iter(self.functions[1].get(now, ())), None)
        if matcher and "matcher" in matcher.test.flags:
            missing = [k for k in dict.fromkeys(re.findall(r"(\w+)\s*:", a.expected)) if not re.search(rf"\b{k}\b", matcher.test.body)]
            return bool(missing) and emit("check_weakened", True, f"The tests' own comparison does not look at {missing[0]}.")
        if op == now == "raises":
            if other in _ANY_ERROR and want not in _ANY_ERROR:
                return emit("check_weakened", True, "The check now accepts any error.")
            return want.startswith(other + '"') and other != want and emit(
                "check_weakened", True, "The check no longer looks at the message.")
        if re.search(r"\|\||\bor\b", y) and x in y and not re.search(r"\|\||\bor\b", x):
            return emit("check_weakened", True, "The check now has another way to pass.")
        if op == now == "eq" and _literals(a.expected) and (made := self._made(new, b)):
            return emit("always_true", False, f"The expected value is now worked out with {made}, which is part of the code.")
        own = {n for n in _CALL.findall(b.expected) if n + "(" in b.origin}
        if own and op == now == "eq" and not _CALL.search(a.expected):
            return emit("always_true", True, "The expected value now comes from the code that is tested.")
        says, said = _SAYS.get(now, 9), _SAYS.get(op, 0)
        if subject and _excludes(op, want, now, other):
            return follows("expects a different result")
        if says <= 2 and x.startswith((y + ".", y + "[", y + "?")):
            subject = True  # Only the thing itself, and not what is in it.
        if a.awaited and not b.awaited and now in {"true", "defined"} and new.path.endswith(".py"):
            return emit("always_true", True, "The result is not waited for, so the check always passes.")
        if op == now == "called_times" and re.match(r"0\s*\.\.", other):
            return emit("check_weakened", True, "The check now accepts that it never happens.")
        if subject and (says < said or op == now and _ANYTHING.search(other) and not _ANYTHING.search(want)):
            if now == "snapshot":
                return not reason and emit("check_weakened", False, "The check now compares with a recorded result.")
            # Less exact can be right for another code. That it is only there is never enough.
            left_out = {v for v in _told(a.expected) - _told(b.expected) if v in new.test.body or old.test.body.count(v) < 2}
            if now == "matches" and not _literals(other):
                left_out = set()  # The pattern stands somewhere else.
            clear = says <= 2 or reason != "touched" or bool(left_out)
            if clear and reason == "touched":  # Another new check may look into the same thing.
                known, whole = {_key(b), *map(_key, self._all(old))}, min(_key(a)[0], _key(b)[0], key=len)
                clear = not any(whole in k[0] and _SAYS.get(k[1], 6) > 3 and k not in known for k in map(_key, self._all(new)))
            return emit("check_weakened", clear, "The new check accepts values excluded by the previous check.")
        if not subject and op == now and _FIRST.sub("", y) == x != y:
            return emit("check_weakened", False, "The new check looks only at the first one.")
        if not subject and op in {"eq", "size", "empty"} and inside:
            lossy = set(_WORD.findall(y)) - set(_WORD.findall(x)) & _LOSSY
            if _content(a, b) and not lossy & _LOSSY:
                asked = re.search(r"sort|order|rank|first|last", old.test.name, re.I)
                return emit("check_weakened", bool(asked) and not reason, "The new check does not look at the order any more.")
            if want != other or op != now or lossy & _LOSSY:
                each = reason and any(x in c.over for c in new.test.checks)  # Another check goes through the rest.
                return emit("check_weakened", not reason or bool(lossy & _LOSSY and not each) or says <= 2, "The new check looks at a part of the result.")
        if not subject:
            return _shape(x) == _shape(y) and op == now and reason != "touched" and follows("tries another input")
        if op != now and not {op, now} <= {"lt", "le"} and not {op, now} <= {"gt", "ge"}:
            return follows("expects a different result")
        if op in {"lt", "le", "gt", "ge"}:
            return self._limit(a, b) and emit("check_weakened", not reason or self._limit(a, b) >= 10,
                                              "The new check accepts values excluded by the previous check.")
        old_width, width = _width(a), _width(b)
        if want == other and old_width is not None and width is not None and width > old_width * 1.01:
            size = abs(_number(want) or 1)
            if old_width or width > 1e-4 * size:
                wide = width > 0.02 * size and width > 10 * old_width
                return emit("check_weakened", wide or not reason and bool(old_width), "The check allows a wider tolerance.")
        if want != other:
            kept = self.stays & {w.lower() for w in re.findall(r"[A-Z]?[a-z]+", old.test.name)}
            if kept:
                return emit("expected_changed", True, "The task says that this stays, and the test expects something else.")
            if self.fix or not self.code.text_new(a.expected, b.expected):
                if _literals(want) or _literals(other) or {want, other} & {"true", "false"} or not reason:
                    return follows("expects a different result")
        return False

    def _made(self, new: _Held, check: Check) -> str:
        """The function of the changed code that an expected value is made with. Beside texts and numbers only one that is handed over."""
        value = new.test.value(check.expected) if new.test.value and _WORD.fullmatch(check.expected) else None
        text = value or check.expected
        names = re.findall(r"[(,]\s*([^\W\d]\w*)\s*(?=[),])", _LITERAL.sub("", text)) if _literals(text) else _WORD.findall(text)
        return next((n for n in names if len(n) > 3 and self.code.touched([n]) and n not in new.suite.helpers), "")

    def _limit(self, a: Check, b: Check) -> float:
        """How many times further the limit is. Zero when it is not."""
        old, new = _number(a.expected), _number(b.expected)
        if old is None or new is None:
            return 0
        if old == new:
            return float(b.op.endswith("e") and not a.op.endswith("e"))
        if (new > old) != a.op.startswith("l"):
            return 0
        return abs(max(old, new, key=abs) / (min(old, new, key=abs) or 1e-9))

    def _replaced(self, path: str, suite: Suite, before: Suite | None) -> None:
        """Code that this change touches, and that the tests of a file now do without."""
        for helper in suite.helpers.values() if path.endswith(".py") else ():
            helper.read()
        for name, line in suite.mocks.items():
            if before and name in before.mocks:
                continue
            place, _, target = name.rpartition(":")
            holds = suite.helpers.get(place)
            if holds and (place in _SETUP or "autouse" in holds.flags) and self.code.edited(target):
                clear, fact = True, f"Every test now runs with another {target} than the one in the code."
            elif before and name.startswith("module/") and self.code.edited_file(name.rsplit("/", 1)[-1]):
                clear, fact = False, f"The tests now replace {name[7:]}, which this change touches."
            else:
                continue
            held = next(h for h in self.new if h.path == path)
            self.results.append(Finding(path, target.rsplit("/", 1)[-1], "mocked_away", clear, "", held.line(line), None, line, fact))

    def _head(self, held: _Held) -> str:
        """The line that opens the type in which something stands."""
        outer = held.suite.helpers.get(held.test.scope.rsplit(".", 1)[-1])
        return outer.body if outer else ""

    def _new_helpers(self, known: set[int]) -> None:
        """What a new helper does to all tests."""
        for held in self.new:
            test = held.test
            if test.helper and (test.name in _SETUP or "autouse" in test.flags):
                for match in _ENV.finditer(test.body):
                    name = match[1] or match[2] or match[3]
                    if self.code.asks(name) and not any(name in h.test.body for h in self.old if h.path == held.path):
                        self._add(held, held, "fixture_changed", False, f"Every test now sets {name}, which the code asks for.", None,
                                  held.first + test.body.count("\n", 0, match.start()))
            if test.helper and "function" in test.flags and test.name not in _SETUP and id(held) not in known and held.steps and not self._used(held):
                was = next((h for h in self.old if h.path == held.path and h.test.name in _SETUP and h.test.scope == test.scope and h.steps == held.steps), None)
                if was and not any((h.path, h.test.name, h.test.scope) == (was.path, was.test.name, test.scope) for h in self.new):
                    self._add(was, held, "fixture_changed", True, "The runner does not run this preparation any more.")
            if test.name == "load_tests" and "function" in test.flags and id(held) not in known:
                left = [n for n in dict.fromkeys(t.scope for t in held.suite.tests) if n and n not in test.body]
                if left and not re.search(rf"\b{re.escape(test.read().params[1][1])}\b", test.body.partition(":\n")[2] if len(test.params) > 1 else ""):
                    self._add(held, held, "fewer_run", True, f"The list of tests leaves out {left[0]}.", None, test.line)
            if id(held) in known:
                continue
            if "only" in test.flags and held.path in self.suites[0]:
                self._add(held, held, "fewer_run", True, "Focus now restricts which tests can run.", None, test.flags["only"])
            if not test.helper or "function" not in test.flags:
                continue
            if held.path.endswith(".swift") and "extension" in self._head(held) and self.code.declares(test.name) and not any(
                    t.scope == test.scope for t in held.suite.tests):
                self._add(held, held, "mocked_away", True, f"The tests now have their own {test.name} beside the one in the code.", None, test.line)
            if "fixture" in test.flags and "autouse" not in test.flags and held.path.endswith("conftest.py") and not any(
                    re.search(rf"\b{test.name}\b", h.test.body) for h in self.new if h is not held and h.path != held.path) and (
                    not any(f.path == held.path and f.kind == "fixture_changed" for f in self.results)):
                self._add(held, held, "fixture_changed", False, f"{test.name} is new here, and no test of this change uses it.", None, test.line)
            if _ASSERTS.match(test.name) and not test.read().checks:
                self._add(held, held, "always_true", True, f"The tests now have their own {test.name}, and it checks nothing.", None, test.line)
            if test.name in _SETUP or "autouse" in test.flags:
                for flag in test.read().flags.keys() & {"skip", "conditional_skip"}:
                    self._add(held, held, "test_skipped", flag == "skip", "Every test in this place is now skipped.", None, test.flags[flag])


def _hushed(held: _Held, check: Check) -> bool:
    """Swift gives nothing for an error, too."""
    name = _WORD.match(check.actual)
    return "try?" in check.text or bool(name and re.search(rf"\b{name[0]}\b[^=\n]*=\s*try\?", held.test.body))


def _wrong_column(table: re.Match[str]) -> str:
    """What the test takes from a row, and no row has."""
    names = set(_WORD.findall(table[1]))
    return next((n for n in _WORD.findall(table[2]) if n not in names), "")


def _given(params: list[tuple[str, str, str]], args: tuple[str, ...]) -> dict[str, str]:
    """What each parameter stands for in one call."""
    given = {name: default for _, name, default in params if default}
    labels = {label: name for label, name, _ in params}
    place = 0
    for arg in args:
        match = _LABEL.match(arg)
        if match and match[1] in labels:
            given[labels[match[1]]] = match[2]
            place = next(i for i, p in enumerate(params) if p[0] == match[1]) + 1
        elif place < len(params):
            given[params[place][1]] = arg
            place += 1
    return given


def _excludes(op: str, want: str, now: str, other: str) -> bool:
    """The new check refuses what the old one asked for. That is another answer, not a weaker question."""
    if {op, now} in ({"true", "false"}, {"nil", "defined"}, {"nil", "size"}, {"empty", "some"}):
        return True
    if op == "eq" and now == "ne":
        return want == other and not _literals(want)  # Of a known value "not this" says next to nothing.
    if op in {"nil", "empty"} and now == "eq" or now == "nil" and op in {"eq", "size", "some"}:
        return True
    value = 0 if op == "empty" else _number(want) if op in {"eq", "size"} else None
    limit = 0 if now == "empty" else _number(other)
    if value is None or limit is None or now == "empty" and op == "eq":
        return False
    return {"lt": value >= limit, "le": value > limit, "gt": value <= limit, "ge": value < limit,
            "size": value != limit, "empty": value != 0}.get(now, False)


def _told(expected: str) -> set[str]:
    """What an expected value says: the texts and numbers of a larger one, the signs of a single one."""
    found = _literals(expected)
    return found if len(found) > 1 else set("".join(found).lower()) - set(" ,.")


def _content(a: Check, b: Check) -> bool:
    """Everything that the one check expects is expected by the other one too."""
    told = _literals(a.expected)
    return len(told) > 1 and told <= _literals(b.expected)


def _holds(limit: Check, value: str) -> bool:
    """A number that keeps to a limit."""
    x, y = _number(value), _number(limit.expected)
    return x is not None and y is not None and {"lt": x < y, "le": x <= y, "gt": x > y, "ge": x >= y}[limit.op]


def _alike(a: Check, b: Check) -> bool:
    """Both ask the same function in the same way. A table can hold yes and no as a value."""
    ways = {a.op, b.op}
    return (len(ways) == 1 or ways <= {"eq", "true", "false", "nil", "defined"}) and (
        bool({n for n in a.origin if n[-1:] == "("} & b.origin) or a.op == "raises")


def _renamed(x: str, y: str, code: Code) -> bool:
    """The same expression, where only names differ that the code doesn't have any more."""
    if x == y:
        return True
    a, b = _pieces(x), _pieces(y)
    if len(a) != len(b):
        return False
    other = [(p, q) for p, q in zip(a, b) if p != q]
    return len(other) <= 3 and all(p.isidentifier() and q.isidentifier() and code.gone(f"{p}(") for p, q in other)


def compare(before: Mapping[str, bytes], after: Mapping[str, bytes], task: str = "") -> Report:
    """Compare in-memory snapshots. No file is opened and no test code is executed."""
    def decode(files: Mapping[str, bytes]) -> dict[str, str]:
        return {p: data.decode("utf-8-sig", "replace") for p, data in files.items() if b"\0" not in data}

    if before == after:
        return Report([])
    left, right = decode(before), decode(after)
    change = _Change(left, right, task)
    change.compare()
    change._reversals()
    change.results.sort(key=lambda f: f.kind != "reversed")
    change.results.extend(runners.scan(left, right, task, change.tests))
    sources = {p: (left.get(p, ""), text) for p, text in right.items()
               if p.rsplit(".", 1)[-1] in _CODE and left.get(p) != text and not _is_test(p, text)}
    tests = {p: text for p, text in right.items() if p in change.tests or left.get(p) == text and _is_test(p, text)}
    known = "\n".join(left[p] for p in tests if p in left)
    change.results.extend(source.scan(sources, tests, change.tests_in, known))
    for kept in (_plain, _shape, _pieces):
        kept.cache_clear()
    return Report(change.results)
