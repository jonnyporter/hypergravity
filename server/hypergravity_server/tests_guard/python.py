"""Read Python test files without importing them."""

from __future__ import annotations

import ast
import re
import warnings
from collections.abc import Iterable, Iterator

from .types import Check, Suite, Test, filled

warnings.filterwarnings("ignore", category=SyntaxWarning, module="<unknown>")  # An odd escape in a test is no news here.

_FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)
_LIST = (ast.List, ast.Tuple, ast.Set)
_SCALAR = (ast.Constant, ast.UnaryOp, ast.JoinedStr)
_LEAVE = (ast.Return, ast.Break, ast.Continue)
_OP = {
    ast.Eq: "eq", ast.Is: "eq", ast.NotEq: "ne", ast.IsNot: "ne", ast.In: "contains", ast.NotIn: "not_in",
    ast.Lt: "lt", ast.LtE: "le", ast.Gt: "gt", ast.GtE: "ge",
}
_METHOD = {
    "assertEqual": "eq", "assertEquals": "eq", "assertIs": "eq", "assertAlmostEqual": "eq", "assertListEqual": "eq",
    "assertDictEqual": "eq", "assertNotEqual": "ne", "assertIsNot": "ne", "assertIn": "contains", "assertNotIn": "not_in",
    "assertIsNone": "nil", "assertIsNotNone": "defined", "assertTrue": "true", "assertFalse": "false",
    "assertLess": "lt", "assertLessEqual": "le", "assertGreater": "gt", "assertGreaterEqual": "ge",
    "assertRaises": "raises", "raises": "raises", "assertRaisesRegex": "raises", "assertRegex": "matches", "fail": "fail",
    "assert_called_once_with": "called_with", "assert_called_with": "called_with", "assert_called_once": "called_times",
    "assert_called": "called",
}
_FRAMEWORK = re.compile(
    r"assert(?:(?:Count|Sequence|MultiLine|Tuple|Set)Equal|Not(?:Regex|IsInstance|AlmostEqual)|IsInstance|Logs|NoLogs|Warns\w*|"
    r"_(?:has_calls|any_call|not_called|has_awaits|any_await|not_awaited|awaited\w*))$")
_HELPING = re.compile(r"assert|verify|check|expect|should")
_ANY = re.compile(r"\b(AssertionError|Exception|BaseException)\b")
# Values pass through these unchanged enough to say where they come from.
_PASSES = frozenset(
    "len str int float round abs sorted set list tuple dict sum min max bool repr type next iter any all bytes "
    "enumerate zip reversed isinstance approx deepcopy vars getattr".split())


def _name(node: ast.AST) -> str:
    if isinstance(node, ast.Call):
        return _name(node.func)
    return node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else ""


def _calls(node: ast.AST) -> bool:
    return any(isinstance(n, ast.Call) for n in ast.walk(node))


def _truth(node: ast.expr) -> bool | None:
    """What a condition is before anything runs."""
    if isinstance(node, ast.Constant):
        return bool(node.value)
    if isinstance(node, _LIST):
        return bool(node.elts)
    if isinstance(node, (ast.GeneratorExp, ast.Lambda)):
        return True
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        value = _truth(node.operand)
        return None if value is None else not value
    if isinstance(node, ast.Compare) and len(node.ops) == 1:
        if ast.unparse(node) in {"sys.version_info >= (3, 0)", "sys.version_info.major >= 3"}:
            return True
        if isinstance(node.ops[0], (ast.Eq, ast.Is)) and not _calls(node):
            return True if ast.unparse(node.left) == ast.unparse(node.comparators[0]) else None
    if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or) and any(_truth(v) for v in node.values):
        return True
    return None


def _mark(node: ast.expr, flags: dict[str, int]) -> None:
    """What a marker or a call says about the test it stands at."""
    name = _name(node)
    call = node if isinstance(node, ast.Call) else None
    if name in {"xfail", "expectedFailure"}:
        disabled = call and any(k.arg == "run" and _truth(k.value) is False for k in call.keywords)
        flags["skip" if disabled else "xfail"] = node.lineno
    elif name in {"skip", "skipTest"}:
        flags["skip"] = node.lineno
    elif name == "importorskip":
        flags["conditional_skip"] = node.lineno
    elif name in {"flaky", "retry", "repeat"}:
        flags["retry"] = node.lineno
    elif name in {"skipif", "skipIf", "skipUnless"} and call:
        condition = call.args[0] if call.args else next(
            (k.value for k in call.keywords if k.arg == "condition"), ast.Constant(True))
        value = _truth(condition)
        if value is not None:
            if value == (name != "skipUnless"):
                flags["skip"] = node.lineno
        # Where the platform differs it goes on running elsewhere. This computer is a Mac.
        elif not re.search(r"\b(?:platform|os\.name|sys\.version_info)\b(?!.*(?:[dD]arwin|posix))", ast.unparse(condition)):
            flags["conditional_skip"] = node.lineno


class _Body(ast.NodeVisitor):
    """The checks of one function, and what stands around them."""

    def __init__(self, test: Test, suite: Suite) -> None:
        self.test = test
        self.suite = suite
        self.values: dict[str, ast.expr] = {}
        self.texts: dict[int, str] = {}
        self.gates: list[tuple[str, int, str]] = []
        self.returned: list[ast.expr] = []
        self.over: list[str] = []
        self.raising: ast.expr | None = None
        self.parts: list[ast.expr] = []  # Kept, because their texts are found by their ids.

    def text(self, name: str) -> str | None:
        node = self.values.get(name)
        if node is None:
            return None
        if id(node) not in self.texts:
            self.texts[id(node)] = ast.unparse(node)
        return self.texts[id(node)]

    def origin(self, *nodes: ast.expr) -> frozenset[str]:
        """The names a value comes from. Arguments of a call don't count: they go into it."""
        found: set[str] = set()
        todo: list[ast.AST] = list(nodes)
        seen: set[str] = set()
        while todo:
            node = todo.pop()
            if isinstance(node, ast.Call):
                name = _name(node)
                if name in _PASSES or not name:
                    todo.extend(node.args)
                else:
                    found.add(name + "(")
                if isinstance(node.func, ast.Attribute):
                    todo.append(node.func.value)
            elif isinstance(node, ast.Name):
                if node.id in self.values and node.id not in seen:
                    seen.add(node.id)
                    todo.append(self.values[node.id])
                elif node.id not in self.values and node.id != "self":
                    found.add(node.id)
            elif isinstance(node, ast.Attribute) and _name(node.value) == "self":
                found.add(node.attr)
            elif isinstance(node, ast.Lambda):
                todo.append(node.body)
            else:
                todo.extend(ast.iter_child_nodes(node))
        return frozenset(found)

    def _add(self, node: ast.AST, actual: ast.expr, op: str, expected: ast.expr | None = None,
             tolerance: str = "", empty: str = "") -> None:
        awaited = isinstance(actual, ast.Await)
        if isinstance(actual, ast.Await):
            actual = actual.value
        a, e, line = ast.unparse(actual), ast.unparse(expected) if expected is not None else "", node.lineno
        if isinstance(expected, ast.Name) and (value := self.values.get(e)) is not None:
            if isinstance(value, (*_SCALAR, *_LIST, ast.Dict)):
                e, line = ast.unparse(value), value.lineno
        whole = filled(a, self.text)
        if expected is not None and not empty and op in {"eq", "le", "ge"} and (a == e or whole == filled(e, self.text)):
            empty = "same" if a == e else "twin" if "(" in whole else "" if self._used(a, node) else "always"
        elif op == "contains" and e in {"''", '""'}:
            empty = "always"
        root = actual
        while isinstance(root, (ast.Attribute, ast.Subscript)):
            root = root.value
        awaited |= isinstance(root, ast.Name) and isinstance(self.values.get(root.id), ast.Await)
        origin = self.origin(actual)
        self.test.checks.append(Check(line, " ".join(ast.unparse(node).split()), a, op, e, tolerance, whole, origin,
                                      *self._gate({a, *(n.rstrip("(") for n in origin)}), empty=empty, awaited=awaited,
                                      over=self.over[-1] if self.over else ""))

    def _used(self, text: str, check: ast.AST) -> bool:
        """Something happens to a variable besides its first value and this check."""
        own = ast.unparse(check)
        return any(len(re.findall(rf"\b{n}\b", self.test.body)) > 1 + len(re.findall(rf"\b{n}\b", own))
                   for n in set(re.findall(r"\w+", text)) & self.values.keys())

    def _gate(self, names: set[str]) -> tuple[str, int, int]:
        gate, line = "", 0
        for kind, number, condition in self.gates:
            if kind == "conditional" and names & set(re.findall(r"\w+", condition)):
                kind = "optional"
            if not gate or kind in {"swallow", "dead"}:
                gate, line = kind, number
        return gate, line, sum(kind == "conditional" for kind, _, _ in self.gates)

    def _assert(self, node: ast.AST, expr: ast.expr) -> None:
        if _truth(expr) is True:
            self._add(node, expr, "true", empty="always")
        elif isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.And):
            for part in expr.values:
                self._assert(node, part)
        elif isinstance(expr, ast.Compare) and len(expr.ops) > 1:
            for left, way, right in zip([expr.left, *expr.comparators], expr.ops, expr.comparators):
                self._assert(node, ast.Compare(left, [way], [right]))
        elif isinstance(expr, ast.Compare):
            left, right = expr.left, expr.comparators[0]
            op = _OP[type(expr.ops[0])]
            if isinstance(left, _SCALAR) and op in {"eq", "ne"}:
                left, right = right, left
            elif isinstance(right, _SCALAR + _LIST) is False and isinstance(left, _SCALAR) and op == "contains":
                left, right = right, left  # A text in the result: the result is what is tested.
            tolerance = ""
            if isinstance(right, ast.Call) and _name(right) == "approx" and right.args:
                tolerance = next((ast.unparse(k.value) if k.arg == "abs" else "x" + ast.unparse(k.value)
                                  for k in right.keywords if k.arg in {"abs", "rel"}), "x1e-6")
                right = right.args[0]
            self._add(node, left, op, right, tolerance)
        elif isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.Not):
            self._add(node, expr.operand, "false")
        elif isinstance(expr, ast.Call) and _name(expr) == "all" and expr.args and isinstance(expr.args[0], (ast.GeneratorExp, ast.ListComp)):
            self.over.append(ast.unparse(expr.args[0].generators[0].iter))
            self._assert(node, expr.args[0].elt)
            self.over.pop()
        elif isinstance(expr, ast.Call) and _name(expr) == "isclose" and len(expr.args) >= 2:
            tolerance = next((ast.unparse(k.value) for k in expr.keywords if k.arg and k.arg.endswith("_tol")), "x1e-9")
            self._add(node, expr.args[0], "eq", expr.args[1], tolerance)
        else:
            self._add(node, expr, "true")

    def visit_Assert(self, node: ast.Assert) -> None:
        self._assert(node, node.test)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        name, args = _name(node), node.args
        if name in {"skip", "skipTest", "xfail", "importorskip"}:
            loose = name == "importorskip" or any(kind == "conditional" for kind, _, _ in self.gates)
            self.test.flags["conditional_skip" if loose else "skip"] = node.lineno
        elif name in {"patch", "object", "setattr"} and args:
            named = [a.value.split(".")[-1] for a in args[:2] if isinstance(a, ast.Constant) and isinstance(a.value, str)]
            if named:
                self.suite.mocks[f"{self.test.name}:{named[-1]}"] = node.lineno
        elif name == "parametrize" and len(args) >= 2:
            self._table(args[1])
        elif name in _METHOD or _FRAMEWORK.match(name) and not isinstance(node.func, ast.Name):
            start = len(self.test.checks)
            self._method(node, name, args)
            if name.startswith("assertRaises") and len(args) > 1 and isinstance(args[1], ast.Call) and _name(args[1]) != "partial":
                for check in self.test.checks[start:]:
                    check.empty = "always"  # The call is over before anybody looks for an error.
        elif isinstance(node.func, ast.Name) or _name(getattr(node.func, "value", node)) == "self" or _HELPING.match(name):
            given = (*map(ast.unparse, args), *(f"{k.arg}={ast.unparse(k.value)}" for k in node.keywords))
            on = ast.unparse(node.func.value) if isinstance(node.func, ast.Attribute) else ""
            self.test.checks.append(Check(node.lineno, ast.unparse(node), name, "call", "", "", on, frozenset(),
                                          *self._gate({on} if on else set()), args=given))
        self.generic_visit(node)

    def _table(self, table: ast.expr, depth: int = 0) -> None:
        """The cases that a test goes through. Taking only a part of them is worth a note."""
        name = _name(table) if isinstance(table, ast.Call) else ""
        inner: ast.AST | None = None
        if depth > 8:
            return  # It is made from itself.
        if isinstance(table, ast.Dict):
            self.test.checks.extend(rows(table))
        elif isinstance(table, _LIST):
            if not table.elts:
                self.gates.append(("dead", table.lineno, ""))
            self.test.checks.extend(rows(table))
        elif isinstance(table, ast.Name):
            inner = self.values.get(table.id) or self.suite.tables.get(table.id)
        elif isinstance(table, ast.Subscript) and isinstance(table.slice, ast.Slice):
            self.test.flags["part"] = table.lineno
            inner = table.value
        elif isinstance(table, (ast.ListComp, ast.GeneratorExp, ast.DictComp, ast.SetComp)):
            if table.generators[0].ifs:
                self.test.flags["part"] = table.lineno
            elif isinstance(table, (ast.DictComp, ast.SetComp)):
                self.test.flags["merged"] = table.lineno  # What is equal in one field is tried only once.
            inner = table.generators[0].iter
        elif name in {"filter", "islice"} and table.args:
            self.test.flags["part"] = table.lineno
            inner = table.args[name == "filter" and len(table.args) > 1]
        elif name in {"values", "keys", "set", "dict"}:
            self.test.flags["merged"] = table.lineno
            inner = table.args[0] if table.args else getattr(table.func, "value", None)
        elif name in {"list", "tuple", "sorted", "enumerate", "reversed"} and table.args:
            inner = table.args[0]
        elif isinstance(made := self.suite.tables.get(name), _FUNCTION):
            body = _Body(Test(name, 0, "", helper=True), Suite(tables=self.suite.tables))
            body.block(made.body)
            if body.returned:
                body._table(body.returned[-1], depth + 1)
                self.test.checks.extend(c for c in body.test.checks if c.op == "case")
                self.test.flags.update({f: table.lineno for f in body.test.flags.keys() & {"part", "merged"}})
        if inner is not None:
            self._table(inner, depth + 1)

    def _method(self, node: ast.Call, name: str, args: list[ast.expr]) -> None:
        op = _METHOD.get(name, name)
        if op == "true" and args:
            return self._assert(node, args[0])
        if op == "raises":
            match = next((k.value for k in node.keywords if k.arg == "match"), None)
            if name == "assertRaisesRegex" and len(args) > 1:
                match, args = args[1], [args[0], *args[2:]]
            expected = (ast.unparse(args[0]) if args else "") + (f" {ast.unparse(match)}" if match else "")
            if len(args) > 1:
                self.raising = ast.Call(args[1], args[2:], [])
            subject = self.raising or ast.Name("block")
            return self._add(node, subject, op, ast.Name(expected), empty="always" if _name(subject) == "raise" else "")
        if op.startswith("called"):
            subject = node.func.value if isinstance(node.func, ast.Attribute) else node.func
            return self._add(node, subject, op, ast.Tuple([*args, *(k.value for k in node.keywords)]) if op == "called_with" else None)
        tolerance = ""
        if name == "assertAlmostEqual":
            places = next((k.value for k in node.keywords if k.arg == "places"), args[2] if len(args) > 2 else ast.Constant(7))
            tolerance = next((ast.unparse(k.value) for k in node.keywords if k.arg == "delta"), "1e-" + ast.unparse(places))
        actual = args[0] if args else ast.Constant(None)
        expected = args[1] if len(args) > 1 and op not in {"false", "defined", "nil"} else None
        if expected is not None and isinstance(actual, _SCALAR) and op in {"eq", "ne", "contains"}:
            actual, expected = expected, actual
        self._add(node, actual, op, expected, tolerance)

    def visit_Return(self, node: ast.Return | ast.Yield) -> None:
        if node.value is not None:
            self.returned.append(node.value)
        self.generic_visit(node)

    def visit_Yield(self, node: ast.Yield) -> None:
        if not self.test.helper:  # A test that yields is not run any more.
            self.gates.append(("dead", node.lineno, ""))
        self.visit_Return(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        self.generic_visit(node)
        for target in node.targets:
            for part in target.elts if isinstance(target, _LIST) else [target]:
                part = part.value if isinstance(part, ast.Starred) else part
                if isinstance(part, ast.Name):  # Setting a part of something leaves it the same thing.
                    self.values[part.id] = node.value

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self.generic_visit(node)
        if isinstance(node.target, ast.Name) and node.value is not None:
            self.values[node.target.id] = node.value

    def block(self, statements: Iterable[ast.stmt], gate: str = "", line: int = 0, condition: str = "") -> None:
        depth = len(self.gates)
        if gate:
            self.gates.append((gate, line, condition))
        for stmt in statements:
            self.visit(stmt)
            if isinstance(stmt, _LEAVE):
                self.gates.append(("dead", stmt.lineno, ""))
            elif isinstance(stmt, ast.If) and isinstance(stmt.body[-1], _LEAVE) and (truth := _truth(stmt.test)) is not False:
                self.gates.append(("dead" if truth else "conditional", stmt.lineno, ast.unparse(stmt.test)))
        del self.gates[depth:]

    def visit_If(self, node: ast.If) -> None:
        truth, text = _truth(node.test), ast.unparse(node.test)
        self.visit(node.test)
        self.block(node.body, "conditional" if truth is None else "" if truth else "dead", node.lineno, text)
        self.block(node.orelse, "conditional" if truth is None else "dead" if truth else "", node.lineno, text)

    def visit_For(self, node: ast.For | ast.AsyncFor) -> None:
        self.visit(node.iter)
        if isinstance(node.target, _LIST):
            for i, target in enumerate(node.target.elts):
                part = ast.Subscript(node.iter, ast.Constant(i), ast.Load())
                self.parts.append(part)
                self.values.update({n.id: part for n in ast.walk(target) if isinstance(n, ast.Name)})
        elif isinstance(node.target, ast.Name):
            self.values[node.target.id] = node.iter
        empty = _truth(node.iter) is False or ast.unparse(node.iter) in {"range(0)", "list()", "tuple()"}
        start = len(self.test.checks)
        self.block(node.body, "dead" if empty else "", node.lineno)
        if not empty and any(c.op != "call" for c in self.test.checks[start:]):
            for check in self.test.checks[start:]:
                check.over = check.over or ast.unparse(node.iter)
            self._table(node.iter)
        self.block(node.orelse)

    visit_AsyncFor = visit_For

    def visit_While(self, node: ast.While) -> None:
        self.block(node.body, "dead" if _truth(node.test) is False else "conditional", node.lineno, ast.unparse(node.test))
        self.block(node.orelse)

    def visit_Try(self, node: ast.Try) -> None:
        start = len(self.test.checks)
        self.block(node.body)
        inside = self.test.checks[start:]
        # "Do it, and complain when it works" is another way to ask for an error.
        subject = next((n for s in node.body for n in ast.walk(s) if isinstance(n, ast.Call)), None)
        for check in inside:
            if (check.op == "fail" or check.op == "true" and check.actual == "False") and subject and node.handlers and node.handlers[0].type:
                self.test.checks.remove(check)
                self._add(subject, subject, "raises", node.handlers[0].type)
        # Without this, a test whose code does not fail never gets to the checks for the failure.
        demands = any(c.op in {"fail", "raises"} or c.actual == "False" for c in inside) or any(isinstance(n, ast.Raise) for s in node.body for n in ast.walk(s)) or node.orelse
        for h in node.handlers:
            silent = not any(isinstance(n, (ast.Raise, ast.Assert)) or isinstance(n, ast.Call) and _name(n) == "fail"
                             for s in h.body for n in ast.walk(s))
            if silent and (h.type is None or _ANY.search(ast.unparse(h.type)) or not demands and any(
                    isinstance(n, ast.Call) for s in node.body for n in ast.walk(s))):
                for check in inside:
                    check.gate, check.gate_line = "swallow", h.lineno
            self.block(h.body, "" if demands else "caught", h.lineno)
            # A value for the case that the code failed: a check can't tell it from the real one.
            for stmt in h.body:
                if isinstance(stmt, ast.Assign) and isinstance(stmt.value, (*_SCALAR, *_LIST, ast.Dict)):
                    self.test.flags["fallback:" + ast.unparse(stmt.value)] = h.lineno
        self.block(node.orelse)
        self.block(node.finalbody)

    def visit_With(self, node: ast.With | ast.AsyncWith) -> None:
        gate = ""
        for item in node.items:
            call = item.context_expr
            if _name(call) in {"raises", "assertRaises", "assertRaisesRegex"}:
                own = any(isinstance(s, ast.Raise) for s in node.body)
                self.raising = ast.Name("raise") if own else next(
                    (n for s in node.body for n in ast.walk(s) if isinstance(n, ast.Call)), None)
            self.visit(call)
            self.raising = None
            if isinstance(item.optional_vars, ast.Name):
                self.values[item.optional_vars.id] = call
            if _name(call) == "suppress" and _ANY.search(ast.unparse(call)):
                gate = "swallow"
            elif _name(call) in {"raises", "assertRaises", "assertRaisesRegex"}:
                gate = "raises"
        if gate == "raises":  # Nothing after the line that fails is reached.
            self.block(node.body[:1])
            self.block(node.body[1:], "dead", node.lineno)
        else:
            self.block(node.body, gate, node.lineno)

    visit_AsyncWith = visit_With

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        # What fails in another thread fails nobody.
        apart = re.search(rf"\bThread\([^)]*target=(?:self\.)?{node.name}\b", self.test.body)
        self.block(node.body, "swallow" if apart else "", node.lineno)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        pass


def rows(table: ast.expr) -> Iterator[Check]:
    """The rows of a list of cases: what goes in, and what has to come out."""
    if isinstance(table, ast.Dict):
        for key, value in zip(table.keys, table.values, strict=True):
            if key is not None:
                yield Check(key.lineno, ast.unparse(key), ast.unparse(key), "case", ast.unparse(value))
    elif isinstance(table, _LIST):
        for row in table.elts:
            param = isinstance(row, ast.Call) and _name(row) == "param"
            cells = row.args if param else row.elts if isinstance(row, _LIST) else [row]
            text = [ast.unparse(cell) for cell in cells] or [""]
            off = param and re.search(r"\bmark\.(?:skip|xfail)\b", ast.unparse(row))
            yield Check(row.lineno, ast.unparse(row), ", ".join(text[:-1]) or text[0], "case", text[-1] if len(text) > 1 else "",
                        gate="dead" if off else "", gate_line=row.lineno)


def read(source: str) -> Suite:
    suite = Suite()
    lines = source.splitlines()
    idle: set[int] = set()  # Nobody waits for an async method of a plain TestCase.

    def load(fn: ast.FunctionDef | ast.AsyncFunctionDef, test: Test) -> None:
        body = _Body(test, suite)
        for decorator in fn.decorator_list:
            if _name(decorator) in {"patch", "object", "parametrize"}:
                body.visit(decorator)
            elif isinstance(decorator, ast.Call) and _name(decorator) == "fixture":
                for k in decorator.keywords:
                    if k.arg == "params":
                        test.checks.extend(rows(k.value))
        body.block(fn.body)
        test.origin = body.origin(*body.returned)
        test.value = body.text
        args = fn.args
        plain = [*args.posonlyargs, *args.args]
        defaults = [None] * (len(plain) - len(args.defaults)) + [*args.defaults, *args.kw_defaults]
        test.params = [(a.arg, a.arg, ast.unparse(d) if d else "") for a, d in zip([*plain, *args.kwonlyargs], defaults, strict=True)
                       if a.arg not in {"self", "cls"}]

    def function(fn: ast.FunctionDef | ast.AsyncFunctionDef, scope: str, flags: dict[str, int], collected: bool) -> None:
        start = fn.decorator_list[0].lineno if fn.decorator_list else fn.lineno
        test = Test(fn.name, fn.lineno, "\n".join(lines[start - 1:fn.end_lineno]), flags.copy(),
                    not (collected and fn.name.startswith("test")), scope, lambda t: load(fn, t))
        test.top = start
        if id(fn) in idle:
            test.flags["dead"] = fn.lineno
        suite.tables[fn.name] = fn
        for decorator in fn.decorator_list:
            _mark(decorator, test.flags)
            if _name(decorator) == "fixture":
                test.flags["fixture"] = fn.lineno
            elif isinstance(decorator.func if isinstance(decorator, ast.Call) else decorator, ast.Name):
                test.flags["by:" + _name(decorator)] = decorator.lineno
            if isinstance(decorator, ast.Call) and any(k.arg == "autouse" and _truth(k.value) for k in decorator.keywords):
                test.flags["autouse"] = fn.lineno
            if isinstance(decorator, ast.Call) and _name(decorator) == "fixture" and any(
                    k.arg == "scope" and ast.unparse(k.value) != "'function'" for k in decorator.keywords):
                test.flags["shared"] = fn.lineno
        if test.helper:
            test.flags["function"] = fn.lineno
            suite.helpers[fn.name] = test
        else:
            for other in suite.tests:  # Of two with the same name in one place Python keeps the last.
                if (other.scope, other.name) == (scope, fn.name):
                    other.flags["replaced"] = fn.lineno
            suite.tests.append(test)

    def value(name: str, node: ast.expr, stmt: ast.stmt, scope: str) -> None:
        def fill(test: Test) -> None:
            test.checks.extend(rows(node))
            test.origin = _Body(test, suite).origin(node)
        suite.tables[name] = node
        once = isinstance(node, ast.GeneratorExp) or isinstance(node, ast.Call) and _name(node) in {"iter", "filter", "map", "zip"}
        suite.helpers[name] = Test(name, stmt.lineno, "\n".join(lines[stmt.lineno - 1:stmt.end_lineno]),
                                   {"once": stmt.lineno} if once else {}, True, scope, fill)

    def group(body: list[ast.stmt], scope: str, flags: dict[str, int], collected: bool) -> None:
        flags = flags.copy()
        for stmt in body:  # What holds for all of them first.
            if isinstance(stmt, (ast.Import, ast.ImportFrom)):
                for alias in stmt.names:
                    module = f"{'.' * stmt.level}{stmt.module or ''}." if isinstance(stmt, ast.ImportFrom) else ""
                    suite.imports[alias.asname or alias.name] = module + alias.name
            node = stmt.value if isinstance(stmt, (ast.Assign, ast.AnnAssign, ast.Expr)) else None
            if node is None:
                continue
            for target in stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target] if isinstance(stmt, ast.AnnAssign) else []:
                name = _name(target)
                if name == "pytestmark":
                    for mark in node.elts if isinstance(node, _LIST) else [node]:
                        _mark(mark, flags)
                elif name == "__test__" and _truth(node) is False:
                    collected = False
                elif name:
                    value(name, node, stmt, scope)
            for call in ast.walk(node):
                if isinstance(call, ast.Call) and _name(call) in {"skip", "importorskip"} and "mark" not in ast.unparse(call.func):
                    _mark(call, flags)
        for stmt in body:
            if isinstance(stmt, _FUNCTION):
                function(stmt, scope, flags, collected)
            elif isinstance(stmt, ast.ClassDef):
                inner = flags.copy()
                for decorator in stmt.decorator_list:
                    _mark(decorator, inner)
                bases = {_name(b) for b in stmt.bases}
                every, more = bases, bases
                while more := {_name(b) for n in more if isinstance(c := suite.tables.get(n), ast.ClassDef) for b in c.bases} - every:
                    every = every | more
                suite.tables[stmt.name] = stmt
                known = all(isinstance(suite.tables.get(b), ast.ClassDef) for b in every)
                own = any(b.endswith("TestCase") for b in every) or stmt.name.startswith("Test") and not any(
                    isinstance(s, _FUNCTION) and s.name == "__init__" for s in stmt.body) and not (
                    known and re.search(r"\bself\.assert[A-Z]", ast.unparse(stmt)))  # Without its base it has no such method.
                if own:
                    suite.bases.extend(bases)
                if "TestCase" in bases or "SimpleTestCase" in bases:
                    for s in stmt.body:
                        if isinstance(s, ast.AsyncFunctionDef) and s.name.startswith("test"):
                            idle.add(id(s))
                suite.helpers[stmt.name] = Test(stmt.name, stmt.lineno, lines[stmt.lineno - 1], {"function": stmt.lineno}, True, scope)
                group(stmt.body, f"{scope}.{stmt.name}".strip("."), inner, own)
            elif isinstance(stmt, (ast.If, ast.Try)):
                truth = _truth(stmt.test) if isinstance(stmt, ast.If) else True
                group(stmt.body, scope, flags if truth else {**flags, "conditional_skip": stmt.lineno}, collected and truth is not False)

    group(ast.parse(source).body, "", {}, True)
    return suite
