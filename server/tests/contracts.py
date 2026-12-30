"""Read the helper's routing table and the client call sites. Run from server."""

from __future__ import annotations

import ast
import re
from collections import defaultdict
from pathlib import Path

from hypergravity_server.config import ServerConfig
from hypergravity_server.main import create_app

ROOT = Path(__file__).resolve().parents[2]
Calls = dict[str, list[str]]
_METHOD = r"[A-Z]+"
_LITERAL = r'"([^"\n]+)"'
_SITE = re.compile(r'method:\s*"(' + _METHOD + r')",\s*path:\s*(.*?)(?:,\s*(?:queryItems|timeout|body|bodyData|credentials):|\)\s*$)', re.M)
_PATH = re.compile(r'"(/(?:api/|ws/|health)[^"]*)"')


def key(method: str, path: str) -> str:
    return method + " " + re.sub(r"{[^}]*}", "{}", path.partition("?")[0])


def mounted() -> dict[str, str]:
    app = create_app(config=ServerConfig(token="routes", default_workspace=str(ROOT)), enable_wormhole=False, enable_mdns=False)
    return {
        key(method, r.path): f"{method} {r.path}"
        for r in app.routes for method in getattr(r, "methods", ["WS"])
    }


def _templates(source: str) -> dict[str, str]:
    """Single-expression Swift path builders including nested interpolations."""
    result = {}
    for name, body in re.findall(r"static func (\w+)\([^\n]*-> String \{(.*?)\n    }", source, re.S):
        literal = re.search(r'(?:return |components\.path = |^\s*)' + _LITERAL, body, re.M)
        if literal and (literal[1].startswith(("/", "\\("))):
            result[name] = literal[1] + ("{}" if body.strip().startswith(literal[0].strip() + " +") else "")
    result.update(re.findall(r'static let (\w+) = "(/api/[^"]+)"', source))
    return result


def _expand(expr: str, names: dict[str, str]) -> str:
    expr = expr.strip().removeprefix("try ")
    if match := re.fullmatch(r'(?:Self|APIClient)\.safePathSegment\(.*under: "([^"]+)"\)(.*)', expr):
        return match[1] + "/{}" + _suffix(match[2])
    if expr.startswith(('"', "/")):
        raw = expr.strip('"')
    else:
        ref = re.fullmatch(r"(?:\w+\.)?(\w+)(?:\(.*\))?(.*)", expr)
        assert ref and ref[1] in names, f"Unresolved Swift path {expr}"
        raw = names[ref[1]] + _suffix(ref[2])

    def segment(match: re.Match[str]) -> str:
        arg = match[1].removeprefix("try ")
        if arg.split("(")[0] in names:
            return _expand(arg, names)
        return "{}"

    return re.sub(r"\\\(([^()]*(?:\([^()]*\)[^()]*)*)\)", segment, raw)


def _suffix(expr: str) -> str:
    if not expr:
        return ""
    found = re.fullmatch(r'\s*\+\s*"(/[^"]+)"', expr)
    assert found, expr
    return found[1]


def swift_sites(source: str, elsewhere: dict[str, str] | None = None) -> list[tuple[int, str]]:
    """Calls of one file. Path builders of the file itself come before those from `elsewhere`."""
    source = re.sub(r"(?m)^\s*//[^\n]*", lambda m: "\n" * m[0].count("\n"), source)
    templates = {**(elsewhere or {}), **_templates(source)}
    # A file-private route must not leak into the shared networking templates.
    templates.update(re.findall(r'^private let (\w+) = "(/api/[^"\n]+)"[ \t]*$', source, re.M))
    sites: list[tuple[int, str]] = []

    def add(start: int, method: str, path: str) -> None:
        assert path.startswith("/") and "\\" not in path, path
        sites.append((source.count("\n", 0, start) + 1, key(method, path)))

    for match in _SITE.finditer(source):
        method, expr = match.groups()
        if expr in {"path", "endpoint"}:
            assignments = re.findall(r"let " + expr + r" = (.+)", source[:match.start()])
            assert assignments, match[0]
            expr = assignments[-1]
        add(match.start(), method, _expand(expr, templates))
    for match in re.finditer(r'"([A-Z]+)",\s*"(/(?:api/|health)[^"]*)"', source):
        add(match.start(), match[1], _expand(match[2], {}))
    for match in re.finditer(r'(?:fetchByteRange|downloadFile)\(\s*path:\s*"([^"]+)"', source):
        add(match.start(), "GET", _expand(match[1], {}))
    for match in re.finditer(r'"(/ws/[^"]+)"', source):
        add(match.start(), "WS", _expand(match[1], {}))
    for match in re.finditer(r'case let \.(\w+)\(.*\):\s*return "(/api/[^"]+)"', source):
        method = re.search(r'case [.\w, ]*\.' + match[1] + r'\b.*: return "([A-Z]+)"', source)
        assert method, match[0]
        add(match.start(), method[1], _expand(match[2], {}))
    # An unfamiliar call form must be taught to the reader, never silently omitted.
    assert len(re.findall(r'method:\s*"[A-Z]+"', source)) == len(list(_SITE.finditer(source)))
    for literal in _PATH.findall(source):
        prefix = literal.split("\\(")[0]
        assert any(call.split()[1].startswith(prefix) for _, call in sites), literal
    return sites


def swift() -> Calls:
    result: Calls = defaultdict(list)
    builders: dict[str, str] = {}
    for file in sorted((ROOT / "shared/Networking").rglob("*.swift")):
        builders.update(_templates(file.read_text()))
    for folder in ("shared", "mac/Hypergravity", "ios"):
        for file in sorted((ROOT / folder).rglob("*.swift")):
            if "Tests" in file.parts or file.is_symlink():
                continue
            source = file.read_text()
            if not re.search(r'"/(?:api/|ws/|health)|method:\s*"[A-Z]+"', source):
                continue
            try:
                for line, call in swift_sites(source, builders):
                    result[call].append(f"{file.relative_to(ROOT).as_posix()}:{line}")
            except AssertionError as error:
                raise AssertionError(f"{file.relative_to(ROOT).as_posix()}: {error}") from error
    return result


def _path(expr: ast.expr, variables: dict[str, str]) -> str:
    if isinstance(expr, ast.Constant):
        return str(expr.value)
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Add):
        return _path(expr.left, variables) + _path(expr.right, variables)
    if isinstance(expr, ast.Name):
        return variables.get(expr.id, "{}")
    if isinstance(expr, ast.IfExp):
        return _path(expr.body, variables)
    if isinstance(expr, ast.JoinedStr):
        return "".join(
            _path(part.value, variables) if isinstance(part, ast.FormattedValue) else _path(part, variables)
            for part in expr.values
        )
    return "{}"


def hyg() -> Calls:
    result: Calls = defaultdict(list)
    for file in sorted((ROOT / "server/hypergravity_server/hyg").glob("*.py")):
        tree = ast.parse(file.read_text())
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
        for call in calls:
            if file.name == "more.py" and ast.unparse(call.func) == "Route":
                method, path = (ast.literal_eval(a) for a in call.args[:2])
                result[key(method, path)].append(f"{file.name}:{call.lineno}")
        ends = [_path(c.args[-1], {}) for c in calls if ast.unparse(c.func) == "_until"]
        for fn in (n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef | ast.FunctionDef)):
            variables = {}
            if fn.name == "_run_review":
                variables["path"] = "/api/sessions/{}"
            for node in ast.walk(fn):
                if isinstance(node, ast.Assign):
                    lhs, rhs = node.targets[0], node.value
                    if isinstance(lhs, ast.Tuple) and isinstance(rhs, ast.Tuple):
                        lhs, rhs = lhs.elts[0], rhs.elts[0]
                    value = _path(rhs, variables)
                    if isinstance(lhs, ast.Name) and value.startswith("/api/"):
                        variables[lhs.id] = value
                if not isinstance(node, ast.Call) or not node.args:
                    continue
                name = ast.unparse(node.func)
                if name in {"_Target", "self._reply"}:
                    method, expr = ("POST", node.args[0]) if name == "self._reply" else (ast.literal_eval(node.args[0]), node.args[1])
                elif re.search(r"\b_?mac\.(get|post|put|patch|delete|call)$", name):
                    method, expr = name.split(".")[-1].upper(), node.args[0]
                    if method == "CALL":
                        if ast.unparse(expr) == "target.method" or (file.name == "more.py" and ast.unparse(expr) == "route.method"):
                            continue  # Checked at _Target or Route construction.
                        method, expr = ast.literal_eval(expr), node.args[1]
                    if fn.name == "_reply":
                        continue
                else:
                    continue
                for suffix in ends if "{ends}" in ast.unparse(expr) else [""]:
                    path = _path(expr, variables | {"ends": suffix})
                    if not path.startswith("/api/"):
                        continue  # Calls inside nested functions are also visited with the enclosing bindings.
                    where = f"{file.name}:{node.lineno}"
                    places = result[key(method, path)]
                    if where not in places:
                        places.append(where)
        if file.name == "mac.py":
            for node in ast.walk(tree):
                if isinstance(node, ast.JoinedStr):
                    path = _path(node, {}).removeprefix("{}")
                    if path.startswith(("/ws/", "/health")):
                        result[key("WS" if path.startswith("/ws/") else "GET", path)].append(f"mac.py:{node.lineno}")
    return result


def coming() -> dict[str, str]:
    rows = Path(__file__).with_name("coming_routes.txt").read_text().splitlines()
    result = {key(method, path): piece for method, path, piece in (row.split() for row in rows)}
    assert len(result) == len(rows), "Duplicate method and path in coming_routes.txt"
    return result


def report(routes: dict[str, str], apps: Calls, cli: Calls) -> list[str]:
    pending = coming()
    errors = []
    print(f"{len(routes)} routes, {len(apps)} Swift calls, {len(cli)} hyg calls")
    for call in sorted(apps.keys() | cli.keys() | routes.keys()):
        users = apps.get(call, []) + cli.get(call, [])
        if call not in routes:
            if piece := pending.pop(call, None):
                print(call, "comes with", piece, *users)
            else:
                errors.append("Missing " + " ".join([call, *users]))
        elif not users:
            print("Unused", routes[call])
    for call, piece in pending.items():
        errors.append(f"Remove stale exception from coming_routes.txt: {call} {piece}")
    for error in errors:
        print(error)
    return errors


if __name__ == "__main__":
    raise SystemExit(int(bool(report(mounted(), swift(), hyg()))))
