"""Facts about the effects of an edit. Never include arguments or key values."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterator
from urllib.parse import urlsplit

from .database import database
from .packages import Lines, packages
from .types import Edit, Touch

_AGENT = re.compile(
    r"(?:^|/)(?:AGENTS\.md$|CLAUDE\.md$|\.codex/config\.toml$|\.claude/settings\.json$|"
    r"\.githooks/|\.husky/|hooks/|\.pre-commit-config\.ya?ml$)", re.I,
)
_BUILD = re.compile(
    r"(?:^|/)(?:\.github/workflows/.+\.ya?ml|\.gitlab-ci\.yml|\.circleci/config\.yml|"
    r"project\.ya?ml|project\.pbxproj|.+\.xcconfig|tsconfig(?:\..+)?\.json|"
    r"Makefile|Dockerfile(?:\..+)?|CMakeLists\.txt|build\.gradle(?:\.kts)?|build\.rs)$", re.I,
)
_BUILD_KEYS = {
    "package.json": re.compile(r'"(?:build|prebuild|postbuild|preinstall|install|postinstall|prepare)"\s*:'),
    "pyproject.toml": re.compile(r"^\s*(?:build-backend|backend-path)\s*="),
    "Cargo.toml": re.compile(r"^\s*build\s*="),
    "Package.swift": re.compile(r"\b(?:platforms|swiftSettings|linkerSettings|cSettings)\s*:"),
}
_CODE = {"py", "pyi", "js", "ts", "jsx", "tsx", "mjs", "cjs", "swift", "go", "rs"}
_SHELL = {"sh", "bash", "zsh"}
_CONFIG = {"json", "jsonc", "yml", "yaml", "toml", "env"}
_TERMS = re.compile(
    r"\b(?:(?P<auth>auth|authenticate[ds]?|authentication|authorize[ds]?|authorization|oauth2?|"
    r"log ?in|sign ?in|logout|sign ?out|permissions?|admin|(?:user|has|require)[ .]roles?|"
    r"is ?allowed|access ?control|jwt|bearer|password|chmod|chown|sudo|install -m)"
    r"|(?P<money>money|billing|payments?|refunds?|charges?|prices?|cents|currency|"
    r"invoices?|stripe|purchases?|transactions? ?amount|subtotal|balance)"
    r"|(?P<key>(?:api|private|public|access|signing|encryption|secret) ?keys?|"
    r"secret|access ?token|refresh ?token|keychain|credentials?))\b"
)
_CAMEL = re.compile(r"(?<=[a-z])(?=[A-Z])")
_LITERAL = re.compile(r"""("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\x60(?:\\.|[^\x60\\])*\x60)|(?://|#).*""")
_ADDRESS = re.compile(r"""(?:https?|wss?|ssh|ftp)://[^\s'"<>()\x60\\]+""", re.I)
_LAUNCH = re.compile(
    r"\b(?:subprocess\.(?:run|call|Popen|check_call|check_output)|os\.(?:system|popen|exec\w*)|"
    r"create_subprocess_(?:exec|shell)|exec\.Command(?:Context)?|Command::new|"
    r"exec(?:File)?(?:Sync)?|spawn(?:Sync)?|system|Popen)\s*\(\s*(?:\[|\()?\s*"
    r"|(?:launchPath\s*=|executableURL\s*=\s*URL\(fileURLWithPath:)\s*"
)
_PROGRAM = re.compile(r"""[fbr]?['"\x60]([\w./+-]+)(?=[\s'"\x60])""")
_SHELL_START = re.compile(r"""(?:\w+=(?:"[^"]*"|'[^']*'|[\w./-]+)\s+)*(?:exec\s+)?([\w./][\w./+-]*)(?=\s|$|[;|])""")
_CONTROL = {
    "if", "then", "elif", "else", "fi", "for", "in", "do", "done", "while", "case", "esac",
    "return", "break", "continue", "set", "unset", "export", "local", "exit", "function",
    "trap", "command", "cd", "read", "shift", "source", "true", "false",
}


def _commands(code: str, suffix: str, build: bool) -> Iterator[str]:
    if build and suffix in {"yml", "yaml"}:
        if match := re.match(r"""(?:-\s+)?run:\s*['"]?(.*)""", code):
            code = match[1]
            suffix = "sh"
    if suffix in _SHELL:
        if (match := _SHELL_START.match(code)) and match[1] not in _CONTROL:
            yield match[1]
    elif suffix in _CODE:
        for match in _LAUNCH.finditer(code):
            if any(q.start() < match.start() < q.end() for q in _LITERAL.finditer(code)):
                continue
            if command := _PROGRAM.match(code, match.end()):
                yield command[1]


def _addresses(code: str) -> Iterator[str]:
    for url in _ADDRESS.findall(code):
        try:
            parts = urlsplit(url)
            if parts.hostname and not re.search(r"[{}$%]", parts.netloc.rsplit("@", 1)[-1]):
                yield f"{parts.scheme}://{parts.netloc.rsplit('@', 1)[-1].lower()}"
        except ValueError:
            continue


def _code(line: str, suffix: str) -> str:
    if line.lstrip().startswith(("#", "//", "/*", "*", "--")):
        return ""
    if suffix in _CODE and ('"' in line or "'" in line or "\x60" in line or "#" in line or "//" in line):
        # Preserve quoted lookups such as environ["API_KEY"]. Ignore prose.
        return _LITERAL.sub(
            lambda m: m[0] if m[1] and line.endswith(("[", "getenv(", "get("), 0, m.start()) else " ", line,
        )
    if suffix in _CONFIG:
        return re.split("[:=#]", line, maxsplit=1)[0]
    return line.partition("#")[0]


def _outgoing(text: str, suffix: str, build: bool) -> Iterator[tuple[str, str]]:
    text = text.strip()
    if text.startswith(("#", "//", "/*", "*")):
        return
    if "://" in text:
        if suffix in _CODE:
            text = _LITERAL.sub(lambda m: m[1] or "", text)
        for address in _addresses(text):
            yield "address", address
    if suffix in _SHELL or build or "(" in text or "launchPath" in text:
        for command in _commands(text, suffix, build):
            yield "command", f"Starts {command}"


def _shell_data(lines: Lines) -> set[int]:
    """Here documents and continued arguments are not new commands."""
    skip = set()
    end = ""
    for number, text in enumerate(lines, 1):
        if end:
            skip.add(number)
            if text.strip() == end:
                end = ""
        elif text.endswith("\\"):
            skip.add(number + 1)
        elif match := re.search(r"""(?<!<)<<-?\s*['"]?(\w+)['"]?\s*$""", text):
            end = match[1]
    return skip


def touches(edits: list[Edit], before: dict[str, Lines], after: dict[str, Lines]) -> list[Touch]:
    by_path: dict[str, list[Edit]] = defaultdict(list)
    for edit in edits:
        by_path[edit.at.path].append(edit)
    found: list[Touch] = []
    for path, changes in by_path.items():
        old, new = before.get(path, ()), after.get(path, ())
        first = min(edit.at.number for edit in changes)
        if _AGENT.search(path):
            found.append(Touch("agent", path, first, "Agent instructions or hooks changed"))
            continue
        build = bool(_BUILD.search(path))
        if build:
            found.append(Touch("build", path, first, "Build settings or workflow changed"))
        found.extend(packages(path, old, new))
        name = path.split("/")[-1]
        if settings := _BUILD_KEYS.get(name):
            for edit in changes:
                if not any(side and settings.search(side.text) for side in (edit.old, edit.new)):
                    continue
                if name != "package.json" or re.search(r'"scripts"\s*:\s*\{', "\n".join(old + new)):
                    found.append(Touch("build", path, edit.at.number, "Build settings or workflow changed"))
                    break
            continue

        suffix = name.split(".")[-1].lower()
        if suffix not in _CODE | _SHELL | _CONFIG | {"sql"}:
            continue
        added = sorted(edit.new.number for edit in changes if edit.new)
        if added and (suffix == "sql" or suffix in _CODE):
            found.extend(database(path, new, added))
        if suffix == "sql":
            continue

        skip = _shell_data(new) if suffix in _SHELL else set()
        seen: set[tuple[str, str]] | None = None
        for edit in changes:
            line = edit.at.number
            code = _code(edit.at.text, suffix)
            if edit.old and edit.new:
                code += " | " + _code(edit.old.text, suffix)
            words = code.replace("_", " ")
            if not words.islower():
                words = _CAMEL.sub(" ", words).lower()
            kinds = set()
            for match in _TERMS.finditer(words):
                if (kind := match.lastgroup) and kind not in kinds:
                    found.append(Touch(kind, path, line, f"Changed {match[0]}"))
                    kinds.add(kind)
            if not edit.new or line in skip:
                continue
            for fact in _outgoing(edit.new.text, suffix, build):
                if seen is None:
                    seen = {item for text in old for item in _outgoing(text, suffix, build)}
                if fact not in seen:
                    found.append(Touch(fact[0], path, line, fact[1]))
                    seen.add(fact)
    return found
