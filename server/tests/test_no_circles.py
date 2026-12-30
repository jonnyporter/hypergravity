"""No file of the helper needs itself while it loads.

With a circle the helper still starts, as long as the first file that is loaded happens to be the right one. A test or a
command that begins somewhere else then breaks with "partially initialized module". So there is none.

What to do when this fails: move what both need into a file below both, or, in a package that only collects names, fetch
the name when it is asked for (see `agents/__init__.py`). An import inside of a function is the last resort.
"""

from __future__ import annotations

import ast
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]


def _files() -> dict[str, Path]:
    found = {}
    for path in (HERE / "hypergravity_server").rglob("*.py"):
        parts = list(path.relative_to(HERE).with_suffix("").parts)
        found[".".join(parts[:-1] if parts[-1] == "__init__" else parts)] = path
    return found


def _loaded_with(name: str, path: Path, files: dict[str, Path]) -> set[str]:
    """What Python loads before this file is ready: imports outside of functions, and not those only for type checks."""
    inside = name.split(".") if path.name == "__init__.py" else name.split(".")[:-1]
    found: set[str] = set()

    def add(module: str) -> None:
        parts = module.split(".")
        found.update({".".join(parts[: n + 1]) for n in range(len(parts))} & files.keys())

    def read(body: list[ast.stmt]) -> None:
        for line in body:
            if isinstance(line, ast.Import):
                for one in line.names:
                    add(one.name)
            elif isinstance(line, ast.ImportFrom):
                start = inside[: len(inside) - line.level + 1] if line.level else []
                module = ".".join([*start, *([line.module] if line.module else [])])
                add(module)
                for one in line.names:
                    if f"{module}.{one.name}" in files:
                        add(f"{module}.{one.name}")
            elif isinstance(line, ast.If) and "TYPE_CHECKING" in ast.unparse(line.test):
                read(line.orelse)
            elif isinstance(line, ast.If | ast.Try | ast.With):
                read(line.body)
                read(getattr(line, "orelse", []))
                read(getattr(line, "finalbody", []))
                for handler in getattr(line, "handlers", []):
                    read(handler.body)

    read(ast.parse(path.read_text(encoding="utf-8")).body)
    # Python starts a package before the files in it, so a file that names its own package is no circle.
    return {other for other in found if other != name and not name.startswith(f"{other}.")}


def test_no_file_needs_itself_while_it_loads() -> None:
    files = _files()
    needs = {name: _loaded_with(name, path, files) for name, path in files.items()}
    done: set[str] = set()

    def look(name: str, way: list[str]) -> list[str] | None:
        if name in way:
            return [*way[way.index(name) :], name]
        if name in done:
            return None
        for other in sorted(needs[name]):
            if circle := look(other, [*way, name]):
                return circle
        done.add(name)
        return None

    for name in sorted(files):
        circle = look(name, [])
        assert circle is None, "A circle: " + " needs ".join(one.removeprefix("hypergravity_server.") for one in circle or [])


def test_tracked_source_is_public_safe() -> None:
    from tests.source_privacy import findings, scan

    for sample in (b"/Users/" + b"unlisted", b"f1" * 16, b"dev@" + b"real.org",
                   b"192.168." + b"66.45", b"ghp_" + b"x" * 36, b"00008123-" + b"A" * 16,
                   b"home-" + b"MacBook-Air", b"tail." + b"ts.net", b'ssid' + b'=' + b'"HomeWiFi"',
                   b"account_" + b"f1" * 16):
        assert findings("sample", b"first\n" + sample)[0].startswith("sample:2 ")
    for sample in (b"C:\\Users\\" + b"Unlisted", b"z:\\\\USERS\\\\" + b"Unlisted"):
        assert findings("sample", sample) == ["sample:1 windows_home"]
    # A reviewed example cannot mask new material in the same file or line.
    scene = "windows/dev/scenes/project.js"
    example = next(line for line in (Path(__file__).parents[2] / scene).read_bytes().splitlines() if b"harbor.git" in line)
    assert not findings(scene, example)
    assert findings("elsewhere.js", example)
    assert findings(scene, example + b" " + b"ghp_" + b"x" * 36)[-1].endswith(" key")
    problems = scan()
    assert not problems, "\n".join(problems)
