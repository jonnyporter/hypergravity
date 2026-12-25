"""Evidence that one changed line deserves a closer look."""

from __future__ import annotations

import ast
import re
from collections import defaultdict
from collections.abc import Mapping
from functools import lru_cache

from .types import Edit, Fact, Line


@lru_cache(maxsize=8)
def tree(lines: tuple[str, ...]) -> ast.Module | None:
    try:
        return ast.parse("\n".join(lines))
    except (SyntaxError, ValueError, RecursionError):
        return None


# Safety barriers and unsafe inputs come first, then changes to control flow,
# then values worth checking even without evidence that execution changed.
_SAFETY, _FLOW, _VALUE = 100, 80, 60
_Signals = dict[int, set[str]]


def _ignored(statement: ast.stmt) -> bool:
    if isinstance(statement, ast.Return):
        return statement.value is None or (
            isinstance(statement.value, ast.Constant) and statement.value.value is None
        )
    return isinstance(statement, (ast.Pass, ast.Continue, ast.Break))


def _python(lines: tuple[str, ...]) -> _Signals:
    """Read Python constructs that may be spread across several lines."""
    result: _Signals = defaultdict(set)
    # A single-line signature needs no second walk over the whole module.
    if not any(
        "except" in line or "float" in line or line.rstrip().endswith("\\")
        or ("(" in line and line.count("(") > line.count(")"))
        for line in lines
    ):
        return result
    module = tree(lines)
    if module is None:
        return result
    floats: set[str] = set()
    for node in ast.walk(module):
        if isinstance(node, ast.arguments):
            for value in (*node.defaults, *node.kw_defaults):
                if value is not None:
                    result[value.lineno].add("default")
        elif isinstance(node, ast.ExceptHandler) and all(map(_ignored, node.body)):
            result[node.lineno].add("ignored")
            for action in node.body:
                result[action.lineno].add("ignored")
        elif isinstance(node, (ast.arg, ast.AnnAssign)) and isinstance(node.annotation, ast.Name):
            if node.annotation.id == "float":
                if isinstance(node, ast.arg):
                    floats.add(node.arg)
                elif isinstance(node.target, ast.Name):
                    floats.add(node.target.id)
        elif isinstance(node, ast.Compare) and any(
            isinstance(part, ast.Name) and part.id in floats
            or isinstance(part, ast.Constant) and isinstance(part.value, float)
            for part in (node.left, *node.comparators)
        ):
            result[node.lineno].add("float")
        elif isinstance(node, (ast.If, ast.IfExp, ast.Assert, ast.While, ast.For, ast.AsyncFor)):
            condition = node.iter if isinstance(node, (ast.For, ast.AsyncFor)) else node.test
            tag = "check" if isinstance(node, (ast.If, ast.IfExp, ast.Assert)) else "loop"
            for number in range(condition.lineno, (condition.end_lineno or condition.lineno) + 1):
                result[number].add(tag)
    return result


_TOKENS = re.compile(
    r"\b(?:(?P<check>if|elif|unless|guard|assert|require|precondition|ensure|validate)"
    r"|(?P<branch>else|case|catch|except|switch|match|when)"
    r"|(?P<loop>for|while|until|range)|(?P<wait>await)"
    r"|(?P<lock>(?:\w*_)?lock|Lock|RLock|NSLock|Mutex|mutex|synchronized|acquire|release|Unlock|unlock|\w+Lock)"
    r"|(?P<throw>raise|throw|fatalError|panic))\b"
)
_LITERAL = re.compile(r"""'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"|`(?:\\.|[^`\\])*`""")
_COMPARE = re.compile(r"===?|!==?|<=?|(?<![-=])>=?|&&|\|\||\b(?:and|or|not|is|in)\b|!(?!=)")
_FLOAT = re.compile(r"\b\d+\.\d+\s*(?:[=!]=|[<>])|(?:[=!]=|[<>])=?\s*\d+\.\d+")
_DEFAULT = re.compile(r"\bdefault\w*\b|\?\?|\bunwrap_or\b|\bgetenv\b|\.get\s*\([^)]*,", re.I)
_ARGUMENT = re.compile(
    r"(?:\b(?:func|function|fn|def)\b.*\([^)]*|^\w+\s*:\s*[\w.<>?]+\s*"
    r"|=\s*\((?=[^)]*\)\s*=>)[^)]*)(?<![=<>!])=(?!=)"
)
_SQL = re.compile(r"\b(select\b.*\bfrom|update\s+\S+\s+set|delete\s+from|insert\s+into)\b", re.I)
_WHERE = re.compile(r"\bwhere\b", re.I)
_COMMAND = re.compile(r"\b(system|popen|exec|execSync|shell_exec|Command|spawn)\s*\(", re.I)
_DYNAMIC = re.compile(r"""\$\{|\\\(|[fF]['"].*\{|\.format\(|(?:format!|Sprintf)\(|['"]\s*[+%]""")
_CATCH = re.compile(
    r"\bcatch\b[^{]*\{\s*(?:return\s*;?\s*)?\}|\btry\?|\bexcept\b.*:\s*pass\b"
    r"|\bif\s+err\s*!=\s*nil\s*\{\s*return\s+nil\s*\}"
)
_BROAD = re.compile(r"except\s*(?:(?:Base)?Exception(?:\s+as\s+\w+)?\s*)?:")
_TRANSACTION = re.compile(r"\b(?:BEGIN|ROLLBACK|COMMIT|SAVEPOINT)\b", re.I)
_MODE = re.compile(r"(?:\bchmod\b|install\s+-m|posixPermissions|\bmode\s*=)\D*0?o?[0-7]{3,4}\b")
_CONFIG = {"toml", "json", "yaml", "yml"}
_SHELL = {"sh", "bash", "zsh"}


def _code(line: Line) -> str:
    suffix = line.path.rsplit(".", 1)[-1].lower()
    comment = "#" if suffix in _SHELL or suffix in {"py", "pyi"} else "--" if suffix == "sql" else "//"
    return _LITERAL.sub("", line.text).partition(comment)[0].strip()


def _flow(old: Line, new: Line, shared: set[str]) -> str:
    label = "The loop bound or iteration" if "loop" in shared else "The condition"
    before, after = _COMPARE.findall(_code(old)), _COMPARE.findall(_code(new))
    if not shared & {"loop", "check"}:
        if before == after:
            return ""
        label = "A comparison or logical operator"
    difference = set(before) ^ set(after)
    if difference in ({"<", "<="}, {">", ">="}):
        return f"{label} changed at the equality boundary"
    if difference in ({"not"}, {"!"}):
        return f"{label} changed by a negation"
    return f"{label} changed"


def _where_follows(line: Line, lines: tuple[str, ...]) -> bool:
    """Do not call a multiline update unbounded when WHERE comes later."""
    for index in range(line.number - 1, len(lines)):
        source, end, _ = lines[index].partition(";")
        if index >= line.number and _SQL.search(source):
            break
        if _WHERE.search(source):
            return True
        if end:
            break
    return False


def _signals(line: Line | None, files: dict[str, tuple[str, ...]], cache: dict[str, _Signals]) -> set[str]:
    if line is None:
        return set()
    code = line.text.strip()
    if not code or code.startswith(("#", "//", "--", "/*")):
        return set()
    suffix = line.path.rsplit(".", 1)[-1].lower()
    if suffix in _CONFIG:
        return {"setting"} if "=" in code or ":" in code else set()

    plain = _code(line)
    flags = {token.lastgroup for token in _TOKENS.finditer(plain) if token.lastgroup}
    if suffix in {"py", "pyi"}:
        if line.path not in cache:
            cache[line.path] = _python(files[line.path])
        flags.update(cache[line.path].get(line.number, ()))
    if suffix in _SHELL and plain.startswith(("[", "test ")):
        flags.add("check")
    if _CATCH.search(plain):
        flags.add("ignored")
    if "except" in plain and _BROAD.match(plain):
        flags.add("broad")
    if _DEFAULT.search(plain) or ("=" in plain and _ARGUMENT.search(plain)):
        flags.add("default")
    if "." in plain and _FLOAT.search(plain) and _COMPARE.search(plain):
        flags.add("float")
    sql = _SQL.search(code)
    if (sql or suffix == "sql" or code.upper().startswith("WHERE ")) and _WHERE.search(code):
        flags.add("where")
    if sql and sql[1].lower().startswith(("update", "delete")) and not _where_follows(line, files[line.path]):
        flags.add("unbounded")
    if (suffix == "sql" or "execute" in plain or ".rollback(" in plain) and _TRANSACTION.search(code):
        flags.add("transaction")
    if _MODE.search(plain):
        flags.add("permissions")
    if "shell" in plain and re.search(r"\bshell\s*[:=]\s*(?:True|true)\b", plain):
        flags.add("shell")
    if _DYNAMIC.search(code) or (suffix in _SHELL and "$" in code):
        if sql or re.search(r"\b(execute|query|executescript)\s*\(", code):
            flags.add("query")
        if _COMMAND.search(code) or (suffix in _SHELL and re.search(r"\b(eval|sh\s+-c|bash\s+-c)\b", code)):
            flags.add("command")
    return flags


def risks(
    edits: list[Edit],
    before: dict[str, tuple[str, ...]],
    after: dict[str, tuple[str, ...]],
    covered: Mapping[str, set[int]] | None,
) -> dict[Line, list[Fact]]:
    result: dict[Line, list[Fact]] = {}
    base: dict[str, _Signals] = {}
    head: dict[str, _Signals] = {}
    for edit in edits:
        old, new = edit.old, edit.new
        was = _signals(old, before, base)
        now = _signals(new, after, head)
        facts: list[Fact] = []
        for tag, label in (
            ("check", "A check was removed"),
            ("lock", "A lock operation was removed"),
            ("wait", "An await was removed"),
            ("throw", "An error is no longer raised here"),
            ("where", "A query lost its WHERE condition"),
            ("transaction", "A transaction boundary was removed"),
        ):
            if tag in was and tag not in now:
                facts.append(Fact(label, _SAFETY))
        for tag, label in (
            ("ignored", "An error may be swallowed"),
            ("query", "Text is inserted into a query"),
            ("command", "Text is inserted into a command"),
            ("unbounded", "A write has no WHERE condition"),
            ("shell", "The command now runs through a shell"),
        ):
            if tag in now and tag not in was and not (tag == "unbounded" and "where" in was):
                facts.append(Fact(label, _SAFETY))
        if old and new:
            if "query" in was and "query" in now and new.text.count("{") > old.text.count("{"):
                facts.append(Fact("More text is inserted into a query", _SAFETY))
            if "broad" in now and "broad" not in was and "except" in old.text:
                facts.append(Fact("The handler now catches a broad class of errors", _SAFETY))
            if "permissions" in now:
                facts.append(Fact("File permissions need checking", _SAFETY))
            if reason := _flow(old, new, was & now):
                facts.append(Fact(reason, _FLOW))
            if "setting" in now or "default" in was or "default" in now:
                facts.append(Fact("A setting or default changed", _VALUE))
        if "float" in now:
            facts.append(Fact("A floating point comparison needs checking", _VALUE))
        if new and covered is not None and new.path in covered and new.number not in covered[new.path]:
            if (now - was) & {"check", "branch", "loop"}:
                facts.append(Fact("No test reached this branch", _FLOW))
        if facts:
            result[edit.at] = facts
    return result
