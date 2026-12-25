"""Read Python test definitions without importing the module."""

from __future__ import annotations

import ast
import re

from .types import Check, Test

_FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)
_OP = {
    ast.Eq: "eq", ast.Is: "eq", ast.NotEq: "ne", ast.IsNot: "ne",
    ast.In: "contains", ast.NotIn: "not_in", ast.Lt: "lt", ast.LtE: "le",
    ast.Gt: "gt", ast.GtE: "ge",
}
_METHOD = {
    "assertEqual": "eq", "assertEquals": "eq", "assertIs": "eq",
    "assertAlmostEqual": "eq", "assertNotEqual": "ne", "assertIsNot": "ne",
    "assertIn": "contains", "assertNotIn": "not_in", "assertIsNone": "nil",
    "assertIsNotNone": "defined", "assertTrue": "true", "assertFalse": "false",
    "assertLess": "lt", "assertLessEqual": "le", "assertGreater": "gt",
    "assertGreaterEqual": "ge", "assertRaises": "raises", "raises": "raises",
    "assertRaisesRegex": "raises", "fail": "fail",
}


def _name(node: ast.AST) -> str:
    if isinstance(node, ast.Attribute):
        return node.attr
    return node.id if isinstance(node, ast.Name) else ""


def _truth(node: ast.expr) -> bool | None:
    if isinstance(node, ast.Constant):
        return bool(node.value)
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return bool(node.elts)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        value = _truth(node.operand)
        return None if value is None else not value
    if isinstance(node, ast.Compare) and len(node.ops) == 1:
        if ast.unparse(node) in {"sys.version_info >= (3, 0)", "sys.version_info.major >= 3"}:
            return True
        if isinstance(node.ops[0], (ast.Eq, ast.Is)) and ast.unparse(node.left) == ast.unparse(node.comparators[0]):
            return True
    if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
        if any(_truth(v) for v in node.values):
            return True
    return None


def _mark(node: ast.expr, flags: dict[str, int]) -> None:
    name = _name(node.func if isinstance(node, ast.Call) else node)
    if name in {"xfail", "expectedFailure"}:
        disabled = isinstance(node, ast.Call) and any(
            k.arg == "run" and _truth(k.value) is False for k in node.keywords
        )
        flags["skip" if disabled else "xfail"] = node.lineno
        return
    if name in {"skip", "skipTest"}:
        flags["skip"] = node.lineno
    if name in {"skipif", "skipIf", "skipUnless"} and isinstance(node, ast.Call):
        condition = node.args[0] if node.args else next(
            (k.value for k in node.keywords if k.arg == "condition"), ast.Constant(True)
        )
        value = _truth(condition)
        if value == (name != "skipUnless"):
            flags["skip"] = node.lineno
        elif value is None and not re.search(r"\b(platform|os\.name|sys\.version_info)\b", ast.unparse(condition)):
            flags["conditional_skip"] = node.lineno


class _Body(ast.NodeVisitor):
    def __init__(self, test: Test) -> None:
        self.test = test
        self.bindings: dict[str, ast.expr] = {}
        self.calls: set[str] = set()
        self.mocks: dict[str, int] = {}
        self.gates: list[tuple[str, int]] = []

    def _add(self, node: ast.AST, actual: ast.expr, op: str, expected: ast.expr | None = None,
             tolerance: str = "") -> None:
        a = ast.unparse(actual)
        e = ast.unparse(expected) if expected is not None else ""
        origin = node
        if isinstance(expected, ast.Name) and (value := self.bindings.get(e)):
            if isinstance(value, (ast.Constant, ast.List, ast.Tuple, ast.Dict, ast.UnaryOp)):
                e = ast.unparse(value)
                origin = value
            elif ast.unparse(value) == a:
                e = a
        if a in self.bindings and ast.unparse(self.bindings[a]) == e:
            a = e
        for kind, line in self.gates:
            self.test.flags[kind] = line
        self.test.checks.append(Check(origin.lineno, ast.unparse(node), a, op, e, tolerance))

    def _assert(self, node: ast.AST, expr: ast.expr) -> None:
        if isinstance(expr, ast.Compare) and len(expr.ops) == 1:
            expected = expr.comparators[0]
            tolerance = ""
            if isinstance(expected, ast.Call) and _name(expected.func) == "approx" and expected.args:
                tolerance = next((ast.unparse(k.value) for k in expected.keywords
                                  if k.arg in {"abs", "rel"}), "1e-6")
                expected = expected.args[0]
            self._add(node, expr.left, _OP[type(expr.ops[0])], expected, tolerance)
        elif isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.Not):
            self._add(node, expr.operand, "false")
        elif isinstance(expr, ast.Call) and _name(expr.func) == "isclose" and len(expr.args) >= 2:
            tol = next((ast.unparse(k.value) for k in expr.keywords if k.arg.endswith("_tol")), "1e-9")
            self._add(node, expr.args[0], "eq", expr.args[1], tol)
        elif _truth(expr) is True:
            self._add(node, ast.Constant(True), "true")
        else:
            self._add(node, expr, "true")

    def visit_Assert(self, node: ast.Assert) -> None:
        self._assert(node, node.test)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        name = _name(node.func)
        args = node.args
        if name in {"skip", "skipTest", "xfail"}:
            key = "conditional_skip" if self.gates else "skip"
            self.test.flags[key] = node.lineno
        elif name in {"patch", "object", "setattr", "Mock", "MagicMock"}:
            if name in {"patch", "setattr", "object"} and args:
                target = args[1] if name in {"setattr", "object"} and len(args) >= 2 + (name == "setattr") else args[0]
                if isinstance(target, ast.Constant) and isinstance(target.value, str):
                    self.mocks[target.value.split(".")[-1]] = node.lineno
        elif name == "parametrize" and len(args) >= 2 and isinstance(args[1], (ast.List, ast.Tuple)):
            rows = args[1].elts
            if not rows:
                self.test.flags["dead"] = args[1].lineno
            for row in rows:
                if isinstance(row, (ast.List, ast.Tuple)) and len(row.elts) >= 2:
                    self._add(row, ast.Tuple(row.elts[:-1]), "case", row.elts[-1])
                else:
                    self._add(row, row, "case")
        elif name in _METHOD or name.startswith("assert"):
            op = _METHOD.get(name, name)
            if op == "true" and args:
                self._assert(node, args[0])
            else:
                tol = ""
                if name == "assertAlmostEqual":
                    tol = next((ast.unparse(k.value) for k in node.keywords if k.arg == "delta"), "")
                    if not tol:
                        places = next((k.value for k in node.keywords if k.arg == "places"),
                                      args[2] if len(args) > 2 else ast.Constant(7))
                        tol = "1e-" + ast.unparse(places)
                expected = args[1] if len(args) > 1 and op not in {"false", "defined", "nil"} else None
                self._add(node, args[0] if args else ast.Constant(None), op, expected, tol)
        elif name:
            self.calls.add(name)
        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        for target in node.targets:
            name = _name(target)
            if isinstance(target, ast.Name):
                self.bindings[name] = node.value
            if isinstance(node.value, ast.Call) and _name(node.value.func) in {"Mock", "MagicMock", "AsyncMock"}:
                self.mocks[name] = node.lineno
        self.generic_visit(node)

    def _block(self, statements: list[ast.stmt], gate: str = "", line: int = 0) -> None:
        depth = len(self.gates)
        if gate:
            self.gates.append((gate, line))
        for stmt in statements:
            self.visit(stmt)
            if isinstance(stmt, (ast.Return, ast.Break, ast.Continue)):
                self.gates.append(("dead", stmt.lineno))
        del self.gates[depth:]

    def visit_If(self, node: ast.If) -> None:
        truth = _truth(node.test)
        self._block(node.body, "conditional" if truth is None else "" if truth else "dead", node.lineno)
        self._block(node.orelse, "conditional" if truth is None else "dead" if truth else "", node.lineno)
        if node.body and isinstance(node.body[-1], ast.Return) and truth is not False:
            self.gates.append(("dead" if truth else "conditional", node.lineno))

    def visit_For(self, node: ast.For) -> None:
        empty = _truth(node.iter) is False or ast.unparse(node.iter) in {"range(0)", "list()", "tuple()"}
        self._block(node.body, "dead" if empty else "", node.lineno)
        self._block(node.orelse)

    def visit_While(self, node: ast.While) -> None:
        self._block(node.body, "dead" if _truth(node.test) is False else "conditional", node.lineno)
        self._block(node.orelse)

    def visit_Try(self, node: ast.Try) -> None:
        start = len(self.test.checks)
        self._block(node.body)
        for h in node.handlers:
            if start < len(self.test.checks) and (
                h.type is None or re.search(r"\b(AssertionError|Exception|BaseException)\b", ast.unparse(h.type))
            ) and all(isinstance(s, (ast.Pass, ast.Return, ast.Continue, ast.Expr)) for s in h.body):
                if not any(isinstance(s, ast.Expr) and isinstance(s.value, ast.Call)
                           and _name(s.value.func) in {"fail", "raise"} for s in h.body):
                    self.test.flags["swallow"] = h.lineno
            self._block(h.body)
        self._block(node.orelse)
        self._block(node.finalbody)

    def visit_With(self, node: ast.With) -> None:
        for item in node.items:
            call = item.context_expr
            self.visit(call)
            if isinstance(call, ast.Call) and _name(call.func) == "suppress" and any(
                _name(arg) in {"AssertionError", "Exception", "BaseException"} for arg in call.args
            ):
                self._block(node.body, "swallow", node.lineno)
                return
        self._block(node.body)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        pass

    visit_AsyncFunctionDef = visit_FunctionDef


def read(source: str) -> list[Test]:
    tree = ast.parse(source)
    lines = source.splitlines()
    tests: list[Test] = []
    flags: dict[str, int] = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and any(_name(t) == "pytestmark" for t in stmt.targets):
            _mark(stmt.value, flags)
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
            _mark(stmt.value, flags)
    for group in [tree, *(s for s in tree.body if isinstance(s, ast.ClassDef))]:
        inherited = flags.copy()
        collected = True
        if isinstance(group, ast.ClassDef):
            collected = group.name.startswith("Test") or any(_name(b).endswith("TestCase") for b in group.bases)
            for decorator in group.decorator_list:
                _mark(decorator, inherited)
        for fn in group.body:
            if not isinstance(fn, _FUNCTION):
                continue
            start = fn.decorator_list[0].lineno if fn.decorator_list else fn.lineno
            body = "\n".join(lines[start - 1:fn.end_lineno])
            test = Test(fn.name, fn.lineno, body, [], inherited.copy(), not (collected and fn.name.startswith("test")))
            visitor = _Body(test)
            for decorator in fn.decorator_list:
                _mark(decorator, test.flags)
                if isinstance(decorator, ast.Call) and _name(decorator.func) in {"patch", "object", "parametrize"}:
                    visitor.visit(decorator)
            visitor._block(fn.body)
            for name in visitor.mocks.keys() & visitor.calls:
                test.flags["mock"] = visitor.mocks[name]
            if not test.helper or test.checks:
                tests.append(test)
    return tests
