"""Which names a project reads from its surroundings, and which of them it cannot do without.

This does not understand the code. It knows how each language asks for such a name, and what stands there when
there is another way. In doubt a name is not needed: somebody who is told of a key that nobody needs looks for it.
"""

from __future__ import annotations

import asyncio
import os
import re
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from typing import Literal

from .. import platform
from ..git_run import ask, end, start
from ..git_work import TOOL_FOLDERS
from .env import is_risky
from ..platform import at

# On a Mac with a lot of other work. Otherwise a project with 50,000 files takes less than two.
_SECONDS = 15.0
_MOST_FILES, _LARGEST = 4_000, 400_000
_MOST_NAMES = 200

How = Literal["needed", "optional", "set"]


@dataclass(frozen=True)
class Read:
    name: str
    path: str
    line: int


@dataclass
class Reads:
    """Each name with the first place where it stands."""

    anywhere: dict[str, Read] = field(default_factory=dict)
    needed: dict[str, Read] = field(default_factory=dict)


_NAME = r"[A-Za-z_][A-Za-z0-9_]*"
_QUOTED = rf"\s*[\"'`]({_NAME})[\"'`]\s*"
_JS_ENV = r"\b(?:process\.env|import\.meta\.env|Bun\.env)\b"
_ASKS = {
    "js": rf"{_JS_ENV}(?:\??\.({_NAME})|(?:\?\.)?\[{_QUOTED}\])|\bDeno\.env\.get\({_QUOTED}\)",
    "python": rf"(?<![\w.])(?:os\.)?(?:environ\[{_QUOTED}\]|environ\.get\({_QUOTED}[,)]|getenv\({_QUOTED}[,)])",
    "environs": rf"(?<![\w.])(?:env(?:\.\w+)?|config)\({_QUOTED}[,)]",
    "go": rf"\bos\.(?:Getenv|LookupEnv)\({_QUOTED}\)",
    "rust": rf"\benv::var(?:_os)?\({_QUOTED}\)|\b(?:option_)?env!\({_QUOTED}[,)]",
    "ruby": rf"\bENV(?:\[{_QUOTED}\]|\.fetch\({_QUOTED}[,)])",
    "php": rf"\$_ENV\[{_QUOTED}\]|(?<![\w>$:])(?:getenv|env)\({_QUOTED}[,)]",
    "swift": rf"\.environment\[{_QUOTED}\]|\bEnvironment\.get\({_QUOTED}\)",
    "compose": rf"(?<!\$)\$(?:\{{({_NAME})(?=\}}|:?[-+?])|({_NAME}))",
}
_PATTERNS = {kind: re.compile(pattern) for kind, pattern in _ASKS.items()}
_TAKEN_APART = re.compile(rf"\b(?:const|let|var)\s*\{{([^{{}}]*)\}}\s*=\s*{_JS_ENV}(?![.\[])")
_KINDS = {
    **dict.fromkeys(("js", "jsx", "ts", "tsx", "mjs", "cjs", "mts", "cts", "vue", "svelte", "astro"), "js"),
    "py": "python", "go": "go", "rs": "rust", "rb": "ruby", "erb": "ruby", "rake": "ruby", "ru": "ruby", "php": "php",
    "swift": "swift",
}  # fmt: skip
_COMPOSE = re.compile(r"(docker-)?compose[\w.-]*\.ya?ml", re.IGNORECASE)
# What to look for in the first place. Of the files that have it, all is read.
_FIRST = (
    r"process\.env|import\.meta\.env|Bun\.env|Deno\.env|environ|getenv|Getenv|LookupEnv|env::var|env!\(|ENV\["
    r"|ENV\.fetch|(^|[^A-Za-z0-9_])env(\.[a-z]+)?\(|Environment\.get"
)
_NOT_THE_PROGRAM = re.compile(
    r"(^|/)(tests?|__tests__|spec|specs|e2e|cypress|playwright|fixtures?|__fixtures__|__mocks__|mocks|examples?"
    r"|samples?|docs?|vendor|third[_-]party|scripts?|benchmarks?|stories)/"
    r"|(^|/)(test_[^/]*|conftest\.py|[^/]*([._-](test|spec|stories)|\.min|\.d)\.[^/]+)$",
    re.IGNORECASE,
)

# What stands behind it when there is another way, after the end of what is around it.
_AROUND_IT = re.compile(
    r"(?:[)!\s]|,\s*\d+\s*\)|as\s+(?:string|number|any)\b"
    r"|\.(?:trim|toString|strip|lower|upper|to_i|to_s|to_sym)(?:\(\))?)*"
)
_OTHER_WAY = re.compile(
    r"\|\||\?\?|\?[.:\s]|&&|&\.|[=!]=|(?:or|and)\b|\.(?:present|blank|nil|empty)\?|\.(?:presence|length)\b"
)
# In a new line this would be something new.
_OTHER_WAY_BESIDE = re.compile(r"[) \t]*(?:is|in|if|unless|else)\b")
_ONLY_ASKED = re.compile(
    r"(?:\b(?:if|elif|while|unless|and|or|typeof|delete|del|return\s+!!|isset|empty|bool|Boolean)\s*\(?"
    r"|&&|\|\||\?\??|[=!]==?|!!)\s*\(?$"
)
_NOT_THERE = re.compile(r"(?:(?<![!=])!|\bnot\s|\bunless\s*)\(?$")
_GIVES_UP = re.compile(
    r"throw|raise|panic|exit|fatal|abort|\bdie\b|bail|assert|invariant|required|missing|must be set", re.IGNORECASE
)
_GETS_A_NAME = re.compile(rf"\b({_NAME})\s*(?::\s*[\w<>|\s]+)?:?=\s*$")
_COMMENT = dict.fromkeys(("python", "environs", "ruby", "compose"), r"(^|\s)#")
_OTHER_COMMENT = r"(^|[^:])//|^\s*(\*|/\*|#|<!--)"

# Names that the system, a shell, a build or the place where a program runs gives by itself.
_BY_ITSELF = {
    "APPDATA", "APP_ENV", "BASE_URL", "CI", "CLICOLOR", "COLORTERM", "COLUMNS", "COMSPEC", "CONDA_PREFIX", "DEBUG",
    "DEV", "DISPLAY", "DYNO", "ENV", "ENVIRONMENT", "FORCE_COLOR", "HOST", "HOSTNAME", "INIT_CWD", "K_SERVICE",
    "LANG", "LANGUAGE", "LINES", "LOCALAPPDATA", "LOGNAME", "LOG_LEVEL", "MODE", "NODE_ENV", "NO_COLOR", "OLDPWD",
    "OUT_DIR", "PORT", "PROD", "PROGRAMDATA", "PROGRAMFILES", "PWD", "RACK_ENV", "RAILS_ENV", "SSR", "SYSTEMROOT",
    "TEMP", "TERM", "TERM_PROGRAM", "TMP", "TZ", "USER", "USERNAME", "USERPROFILE", "VERBOSE", "VIRTUAL_ENV",
    "WINDIR",
}  # fmt: skip
_GIVEN = re.compile(
    r"LC_|XDG_|NPM_|GITHUB_|GITLAB_|CI_|RUNNER_|VERCEL|NEXT_(RUNTIME|PHASE)|NETLIFY|CF_|RENDER_|RAILWAY_|FLY_|HEROKU_"
    r"|CIRCLE|TRAVIS|JENKINS_|BUILDKITE|AWS_LAMBDA_|AWS_EXECUTION_|KUBERNETES_|RUST_|PYTEST_|VITEST|JEST_|PLAYWRIGHT_"
    r"|TEST_|STORYBOOK|__|XPC_|XCODE_|SWIFT_|SRCROOT|TURBO_|NX_|WSL_|SUDO_",
    re.IGNORECASE,
)
# These begin in the same way, but somebody has to get them: GITHUB_SECRET, CF_API_TOKEN, VERCEL_TOKEN.
_NOT_GIVEN = re.compile(
    r"TOKEN|SECRET|PASS|KEY|CLIENT|CREDENTIAL|WEBHOOK|(APP|ACCOUNT|PROJECT)_ID$|^[A-Z]+_ID$", re.IGNORECASE
)

# Files in which a name can get its value without `.env`.
_SETTINGS = (
    "*Dockerfile*", "*.dockerfile", "*compose*.yml", "*compose*.yaml", "*package.json", "*Makefile", "*justfile",
    "*Procfile*", "*.sh", "*.toml", ".github/*", "*app.json", "*vercel.json", "*render.yaml", "*.tf", "*.plist",
    "*.xcconfig", "*.xcscheme",
)  # fmt: skip


def is_given(name: str) -> bool:
    """Nobody puts it into a file, because it comes by itself."""
    is_given = _GIVEN.match(name) is not None and _NOT_GIVEN.search(name) is None
    return is_given or name.upper() in _BY_ITSELF or is_risky(name)


async def reads_of(root: str) -> Reads:
    """What a project reads. When the time is over, what was found until then."""
    until = time.monotonic() + _SECONDS
    has_git = await ask(root, "rev-parse", "--git-dir") is not None
    programs = [*(f"*.{ending}" for ending in _KINDS), "*config/*.yml"]
    code, composed = await asyncio.gather(
        _grep(root, ["-l", "-E", _FIRST], programs, until, has_git=has_git),
        _grep(root, ["-l", "-F", "$"], ["*compose*.yml", "*compose*.yaml"], until, has_git=has_git),
    )
    paths = [path for path in (code + composed).split("\0") if path and not _NOT_THE_PROGRAM.search(path)]
    # What is nearer to the top is more likely what the person knows.
    paths.sort(key=lambda path: (path.count("/"), path))
    found, optional = await asyncio.to_thread(_look, root, paths[:_MOST_FILES], until)
    asked = [name for name in found.needed if name not in optional and not is_given(name)][:_MOST_NAMES]
    if asked:
        # A name in quotes with a colon, or in front of an equals sign. Dockerfiles need neither.
        one = "|".join(asked)
        pattern = rf"(^|[^A-Za-z0-9_$.{{])({one})[\"']?[ \t]*[:=]|(ENV|ARG)[ \t]+({one})([ \t]|$)"
        how = ["-h", "-o", "-E", pattern]
        places = await _grep(root, how, list(_SETTINGS), until + 0.2, has_git=has_git, is_names=False)
        optional |= set(re.findall(_NAME, places))
    found.needed = {name: found.needed[name] for name in asked if name not in optional}
    return found


async def _grep(
    root: str, what: list[str], where: list[str], until: float, *, has_git: bool, is_names: bool = True
) -> str:
    command = ["git", "grep", "-I", "--no-color", *(["-z"] if is_names else [])]
    command += ["--untracked"] if has_git else ["--no-index", "--exclude-standard"]
    command += [*what, "--", *where]
    command += [f":(exclude,glob)**/{name}/**" for name in sorted(TOOL_FOLDERS)] if not has_git else []
    process = await start(command, root)
    assert process.stdout is not None
    said = b""
    try:
        async with asyncio.timeout(max(0.1, until - time.monotonic())):
            while piece := await process.stdout.read(65536):
                said += piece
            await process.wait()
    except TimeoutError:
        said = said[: said.rfind(b"\0" if is_names else b"\n") + 1]
    finally:
        if process.returncode is None:
            await end(process)
    return said.decode("utf-8", "replace")


def _look(root: str, paths: Iterable[str], until: float) -> tuple[Reads, set[str]]:
    found, optional = Reads(), set()
    for path in paths:
        if time.monotonic() > until:
            break
        try:
            target = os.path.join(root, path)
            if platform.IS_WINDOWS and platform.is_reparse_point(target):
                continue
            file = at.open(target, os.O_RDONLY | at.O_NONBLOCK | at.O_NOFOLLOW | platform.O_BINARY)
        except OSError:
            continue
        with open(file, "rb") as opened:
            data = opened.read(_LARGEST + 1)
        if len(data) > _LARGEST:
            continue
        for name, line, how in reads_in(path, data.decode("utf-8", "replace")):
            if how != "set":
                found.anywhere.setdefault(name, Read(name, path, line))
            if how == "needed":
                found.needed.setdefault(name, Read(name, path, line))
            else:
                optional.add(name)
    return found, optional


def reads_in(path: str, text: str) -> Iterator[tuple[str, int, How]]:
    """Each name that stands in a file, with its line."""
    name, ending = os.path.basename(path), path.rsplit(".", 1)[-1].lower()
    kind = "compose" if _COMPOSE.fullmatch(name) else _KINDS.get(ending)
    if kind is None and ending == "yml" and "<%" in text:
        kind = "ruby"
    if kind is None:
        return
    kinds = [kind]
    if kind == "python" and re.search(r"(?m)^\s*(from|import)\s+(environ|environs|decouple)\b", text):
        kinds.append("environs")
    comment = re.compile(_COMMENT.get(kind, _OTHER_COMMENT))
    for one in kinds:
        for found in _PATTERNS[one].finditer(text):
            begin = text.rfind("\n", 0, found.start()) + 1
            if not comment.search(text, begin, found.start()):
                known = next(group for group in found.groups() if group)
                yield known, text.count("\n", 0, begin) + 1, _how(one, path, text, found)
    if kind == "js":
        for found in _TAKEN_APART.finditer(text):
            line = text.count("\n", 0, found.start()) + 1
            for part in found[1].split(","):
                if known := re.match(rf"\s*({_NAME})\s*(?::\s*{_NAME}\s*)?(=)?", part):
                    yield known[1], line, "optional" if known[2] else "needed"


def _how(kind: str, path: str, text: str, found: re.Match[str]) -> How:
    asks, before = found[0], text[max(0, found.start() - 90) : found.start()]
    after = text[found.end() : found.end() + 240]
    if kind == "compose":
        return "optional" if re.match(r":?[-+]", after) else "needed"
    if re.match(r"\s*=(?![=>])", after):
        return "set"
    if kind == "rust":
        if "env!" in asks:
            return "optional" if asks.startswith("option_") else "needed"
        return "needed" if re.match(r"\s*(\?|\.(expect|unwrap|context|with_context|map_err)\()", after) else "optional"
    if kind == "swift":
        must = after.startswith("!") or re.search(rf"\bguard\s+let\s+{_NAME}\s*=\s*[\w.]*$", before)
        return "needed" if must else "optional"
    has_other = asks.endswith(",") or "LookupEnv" in asks or (".fetch(" in asks and re.match(r"\s*(\{|do\b)", after))
    if has_other or (kind == "php" and re.search(r"\benv\(", asks) and re.search(r"(^|/)config/", path)):
        return "optional"  # Laravel lists all of its settings there, also those of parts that nobody uses.
    if kind == "js" and "import.meta" in asks and not re.search(r"(VITE|PUBLIC|NUXT)_", asks):
        return "optional"
    if _NOT_THERE.search(before):
        return "needed" if _GIVES_UP.search(after) else "optional"
    if _ONLY_ASKED.search(before) or _OTHER_WAY_BESIDE.match(after) or _OTHER_WAY.match(after, _end_of(after)):
        return "optional"
    if (given := _GETS_A_NAME.search(before)) and _is_asked_later(given[1], text[found.end() : found.end() + 4000]):
        return "optional"
    return "needed"


def _end_of(after: str) -> int:
    around = _AROUND_IT.match(after)
    return around.end() if around else 0


def _is_asked_later(name: str, text: str) -> bool:
    """It got a name of its own, and that one may be empty."""
    if re.search(rf"\b{name}\s*(\?\?|\|\||\?[.\s]|&\.|or\b|&&|!==?\s*(\"\"|''|null|nil|None|undefined))", text):
        return True
    for check in re.finditer(rf"\b(if|elif|unless|when)\s*\(?\s*(!|not\s+)?{name}\b(\s*==\s*(\"\"|''))?", text):
        is_against = (check[2] or check[3]) is not None
        if not is_against or not _GIVES_UP.search(text, check.end(), check.end() + 200):
            return True
    return False
