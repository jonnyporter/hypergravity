"""Find public declarations and direct calls in the committed project."""

from __future__ import annotations

import ast
import os
import re
import subprocess
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from .revisions import Changes, git
from .types import Edit, Fact, Line, Touch


@dataclass(frozen=True, slots=True)
class Declaration:
    name: str
    first: int
    header: int
    end: int
    signature: str


def _python(lines: tuple[str, ...], body: list[ast.stmt]) -> Iterator[Declaration]:
    for node in body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if node.name.startswith("_"):
            continue
        first = node.lineno
        start = node.body[0]
        last = start.lineno
        prefix = lines[last - 1].encode()[:start.col_offset].decode().strip()
        header = "\n".join((*lines[first - 1:last - 1], prefix)).strip()
        yield Declaration(node.name, first, first + header.count("\n"), node.end_lineno or last, header)
        if isinstance(node, ast.ClassDef):
            yield from _python(lines, node.body)


_DECL = {
    "js": re.compile(
        r"export\s+(?:default\s+)?(?:async\s+)?(?:function\*?|class|const|let|type|interface|enum)\s+(\w+)"
        r"|(?:module\.)?exports\.(\w+)\s*="
    ),
    "swift": re.compile(
        r"(?:public|open)\s+(?:\w+\s+)*(?:func|class|protocol|enum|struct|var|let|actor)\s+(\w+)"
    ),
    "go": re.compile(r"(?:func|type|var|const)\s+(?:\([^)]*\)\s+)?([A-Z]\w*)"),
    "rs": re.compile(r"pub\s+(?:async\s+|unsafe\s+)*(?:fn|struct|trait|enum|type|const)\s+(\w+)"),
}
_LANG = {
    "py": "py", "pyi": "py", "swift": "swift", "go": "go", "rs": "rs",
    "ts": "js", "tsx": "js", "js": "js", "jsx": "js", "mjs": "js", "cjs": "js",
}


def _language(path: str) -> str:
    return _LANG.get(path.rsplit(".", 1)[-1], "")


def _declarations(lang: str, lines: tuple[str, ...], diff: Changes) -> Iterator[Declaration]:
    if lang == "py":
        if any("def " in line or "class " in line for line in lines):
            if module := diff.tree(lines):
                yield from _python(lines, module.body)
        return
    pattern = _DECL[lang]
    for first, line in enumerate(lines, 1):
        if match := pattern.match(line.lstrip()):
            name = match[match.lastindex or 1]
            header = first
            signature = line.strip()
            while signature.count("(") > signature.count(")") and header < len(lines):
                signature += " " + lines[header].strip()
                header += 1
            # A declaration and its implementation can share a line.
            end = header
            depth = signature.count("{") - signature.count("}")
            while depth > 0 and end < len(lines):
                depth += lines[end].count("{") - lines[end].count("}")
                end += 1
            yield Declaration(name, first, header, end, signature.partition("{")[0].strip())


_CALL = re.compile(
    r"""'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"|\x60(?:\\.|[^\x60\\])*\x60|//.*|#.*|(\w+)\s*\("""
)
_DEFINITION = re.compile(r"\b(?:def|func|fn|function|class|struct|enum|protocol)\s+(?:\([^)]*\)\s+)?$")


def _callers(project: Path, head: str, symbols: set[tuple[str, str]]) -> dict[tuple[str, str], list[str]]:
    """One search includes unchanged callers, even in a bare repository."""
    sites: dict[tuple[str, str], list[str]] = defaultdict(list)
    if not symbols:
        return sites
    languages = {lang for lang, _ in symbols}
    paths = ["*." + ext for ext, lang in _LANG.items() if lang in languages]
    # Git tests each fixed pattern separately. For many names, filter on
    # the opening parenthesis and check identifiers in one pass here.
    patterns = sorted({name for _, name in symbols}) if len(symbols) <= 3 else ["("]
    revision = head + "^{tree}"
    if revision.startswith("-"):  # `git grep` only knows --end-of-options since 2.43, and no name in Git starts like this.
        return sites
    try:
        data = git(
            project, "grep", "--threads=1", "-I", "-n", "-z", "-F", "--no-color",
            "-f", "-", revision, "--", *paths, data="\n".join(patterns).encode(),
        )
    except subprocess.CalledProcessError as exc:
        if exc.returncode == 1:  # No matches.
            return sites
        raise
    prefix = len(os.fsencode(revision)) + 1
    for match in re.finditer(rb"([^\0]+)\0(\d+)\0([^\n]*)\n", data):
        path = os.fsdecode(match[1][prefix:])
        lang = _language(path)
        text = match[3].decode("utf8", "replace")
        for call in _CALL.finditer(text):
            key = lang, call[1]
            if key in symbols and not _DEFINITION.search(text[:call.start()]):
                sites[key].append(f"{path}:{int(match[2])}")
    return sites


def interfaces(
    project: Path, head: str, diff: Changes, edits: list[Edit], facts: dict[Line, list[Fact]],
) -> list[Touch]:
    scopes: dict[tuple[str, bool], dict[int, Declaration]] = {}

    def enclosing(line: Line | None, new: bool) -> Declaration | None:
        if line is None or not (lang := _language(line.path)):
            return None
        key = line.path, new
        if key not in scopes:
            lines = (diff.after if new else diff.before)[line.path]
            scope = scopes[key] = {}
            if lang == "py" and re.search(r"(?:^|/)tests?/|(?:^|/)test_[^/]+\.py$|_test\.py$", line.path):
                return None
            for declaration in _declarations(lang, lines, diff):
                for number in range(declaration.first, declaration.end + 1):
                    scope[number] = declaration
        return scopes[key].get(line.number)

    changed: dict[tuple[str, int], tuple[Line, Declaration]] = {}
    inside = {}
    for edit in edits:
        old, new = enclosing(edit.old, False), enclosing(edit.new, True)
        declaration = new or old
        if declaration is None:
            continue
        line = edit.at
        symbol = _language(line.path), declaration.name
        inside[line] = symbol
        if old and new and old.signature == new.signature:
            continue
        if (edit.new and new and edit.new.number <= new.header) or (
            edit.old and old and edit.old.number <= old.header
        ):
            changed.setdefault((line.path, declaration.first), (line, declaration))

    sites = _callers(project, head, set(inside.values()))
    for line, symbol in inside.items():
        if count := len(sites.get(symbol, ())):
            # Eight callers outweigh an isolated change to sensitive data.
            reason = f"{symbol[1]} has {count} call site" + ("s" if count > 1 else "")
            facts.setdefault(line, []).append(Fact(reason, min(40, 5 * count)))
    return [
        Touch("interface", line.path, line.number, f"Public interface {decl.name} changed",
              tuple(sites.get(inside[line], ())))
        for line, decl in changed.values()
    ]
