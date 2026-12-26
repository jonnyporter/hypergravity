"""Direct dependencies and their sources. A version bump alone adds no package."""

from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Iterator

from .types import Touch

Lines = tuple[str, ...]
_MANIFESTS = {"package.json", "pyproject.toml", "Cargo.toml", "Package.swift", "go.mod"}
_DIRECT = re.compile(r"(?:[\w+.-]+://|(?:git|file|path|github|workspace|link):|[./])")
_PYTHON = re.compile(r"([\w][\w.-]*)(?:\[[^]]*\])?(?=\s|[<>=!~@;(]|$)\s*(?:@\s*(\S+))?")
_SWIFT = re.compile(r'\.package\s*\(\s*(?:name:\s*"([^"]+)",\s*)?(?:url|path):\s*"([^"]+)"')


def _source(spec: object, registry: str) -> str:
    if isinstance(spec, dict):
        for key in ("git", "url", "path", "registry", "source"):
            if isinstance(value := spec.get(key), str):
                return _source(value, value)
    if isinstance(spec, str) and _DIRECT.match(spec):
        # A dependency URL can contain credentials and signed query parameters.
        return re.sub(r"(?<=//)[^/]*@", "", re.split(r"[?#]", spec)[0])
    return registry


def _entries(doc: dict, scope: str = "") -> Iterator[tuple[str, object]]:
    for key, value in doc.items():
        name = f"{scope}.{key}" if scope else key
        if key in {"dependencies", "dev-dependencies", "build-dependencies"} and isinstance(value, dict):
            yield from value.items()
        elif isinstance(value, dict):
            yield from _entries(value, name)
        elif isinstance(value, list) and (
            name in {"project.dependencies", "build-system.requires"} or
            name.startswith(("project.optional-dependencies.", "dependency-groups."))
        ):
            for item in value:
                if isinstance(item, str) and (match := _PYTHON.match(item)):
                    yield match[1], match[2]


def _packages(name: str, lines: Lines) -> Iterator[tuple[str, str, int]]:
    text = "\n".join(lines)
    if name == "Package.swift":
        offset, number = 0, 1
        for match in _SWIFT.finditer(text):
            if text[text.rfind("\n", 0, match.start()) + 1:match.start()].lstrip().startswith("//"):
                continue
            number += text.count("\n", offset, match.start())
            offset = match.start()
            url = _source(match[2], match[2])
            package = match[1] or url.rstrip("/").split("/")[-1].removesuffix(".git")
            yield package, url, number
    elif name == "go.mod":
        group = False
        for number, line in enumerate(lines, 1):
            fields = line.partition("//")[0].split()
            if fields == ["require", "("]:
                group = True
            elif fields == [")"]:
                group = False
            elif group and len(fields) >= 2:
                yield fields[0], "Go modules", number
            elif len(fields) >= 3 and fields[0] == "require":
                yield fields[1], "Go modules", number
    elif name.startswith("requirements"):
        registry = "PyPI"
        for number, line in enumerate(lines, 1):
            if match := re.match(r"\s*(?:--index-url|-i)[= ]+(\S+)", line):
                registry = _source(match[1], registry)
            elif match := _PYTHON.match(line.strip()):
                yield match[1], _source(match[2], registry), number
    else:
        sources = {}
        if name == "package.json":
            doc = json.loads(text)
            if not isinstance(doc, dict):
                return
            entries = (
                (key, spec)
                for section in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies")
                if isinstance(group := doc.get(section), dict)
                for key, spec in group.items()
            )
            registry = "npm"
        else:
            doc = tomllib.loads(text)
            entries = dict(_entries(doc)).items()
            sources = doc
            for field in ("tool", "uv", "sources"):
                section = sources.get(field)
                sources = section if isinstance(section, dict) else {}
            registry = "crates.io" if name == "Cargo.toml" else "PyPI"
        locations: dict[str, int] = {}
        for number, line in enumerate(lines, 1):
            if not line.lstrip().startswith("#"):
                for token in re.findall(r"[@\w./-]+", line):
                    locations.setdefault(token, number)
        for key, spec in entries:
            if key != "python" or name != "pyproject.toml":
                yield key, _source(sources.get(key, spec), registry), locations.get(key, 1)


def packages(path: str, old: Lines, new: Lines) -> list[Touch]:
    name = path.split("/")[-1]
    if name not in _MANIFESTS and not (name.startswith("requirements") and name.endswith((".txt", ".in"))):
        return []
    try:
        known = {(key, source) for key, source, _ in _packages(name, old)}
        found = []
        for key, source, line in _packages(name, new):
            if (key, source) not in known:
                found.append(Touch("package", path, line, f"{key} from {source}"))
                known.add((key, source))
        return found
    except (ValueError, RecursionError):
        # A partially written manifest cannot establish what was added.
        return []
