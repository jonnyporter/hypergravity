"""Changes to test commands, discovery, coverage gates and recorded test data."""

from __future__ import annotations

import json
import re
import shlex
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field

from .types import Check, Finding, Test


_SCRIPT = re.compile(r"\.(?:sh|bash|zsh|bats|command|mk)$|^(?:gnumakefile|makefile|justfile|rakefile|test|tests)$")
_CONFIG = re.compile(
    r"\.(?:ya?ml|ini|cfg|gradle(?:\.kts)?)$|^(?:package\.json|pyproject\.toml|\.coveragerc|"
    r"pom\.xml|conftest\.py|tox\.toml|\.rspec)$|(?:jest|vitest|playwright|mocha|karma|ava|nyc|coverage)\."
)
_DATA = re.compile(r"(?:^|/)(?:__snapshots__|fixtures?|__fixtures__|goldens?|testdata)/|\.(?:snap|golden|expected)$")
_SOURCE = re.compile(r"\.(?:py|[mc]?[tj]sx?|go|swift|rs|kt|java|rb|sh)$")
_RUN = re.compile(
    r"\b(?:pytest|unittest|py\.test|tox|nosetests|jest|vitest|mocha|playwright|rspec|bats|"
    r"(?:swift|cargo|go|make|npm|pnpm|yarn|mvn|gradlew?) (?:run )?tests?|node --test|xcodebuild\b.*\btest|"
    r"run[_-]?tests?|tests?\.\w+)\b"
)
_QUOTED = r"""'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"|\x60(?:\\.|[^\x60\\])*\x60"""
_SHELL_WORD = re.compile(_QUOTED + r"|\\.|#.*")
_MASK = re.compile(r"(?:\|\||;)\s*\{?\s*(?:true\b|:(?=\s|$)|exit\s+0\b|return\s+0\b|echo\b)")
_LIMIT = re.compile(r"(--(?:cov-fail-under|fail-under|lines|functions|branches|statements))[= ]+(\d+(?:\.\d+)?)")
_FILTER = re.compile(
    r"(?<!\S)(--(?:ignore(?:-glob)?|exclude|deselect|skip|grep|filter|testNamePattern|testPathIgnorePatterns)"
    r"|-k|-run|-skip|-m\s+not)[= ]+(\S+)"
)
_NON_TEST = re.compile(r"(?:^|[/\\])(?:__?fixtures?__?|fixtures?|node_modules|vendor|dist|build|\.venv|__pycache__)(?:[/\\]|$)")
_TEST_PATH = re.compile(r"(?:^|[/.\\_*-])(?:tests?|spec|__tests__)(?:$|[/\\.*_-])", re.I)


def _rows(source: str) -> Iterator[tuple[int, str]]:
    """Skip here documents and join command continuations."""
    stop = pending = ""
    start = 1
    for number, row in enumerate(source.splitlines(), 1):
        if stop:
            if row.strip() == stop:
                stop = ""
            continue
        if not pending:
            start = number
        if row.endswith("\\"):
            pending += row[:-1]
            continue
        row, pending = pending + row, ""
        if "<<" in row and (match := re.search(r"""(?<!<)<<-?\s*['"]?(\w+)""", row)):
            if "<<" in _SHELL_WORD.sub("", row):
                stop = match[1]
        yield start, row


_OPS = {"=": "eq", "==": "eq", "!=": "ne", **{f"-{op}": op for op in ("eq", "ne", "lt", "le", "gt", "ge")}}
_HEADER = re.compile(r"""^(?:@test\s+(.+?)|(?:function\s+)?(test\w*)\s*(?:\(\s*\))?)\s*\{""")
_ASSERT = re.compile(r"\s*(?:test\s|\[|assert)")
_OPERATORS = re.compile(r"[;&|]")


def _assertion(args: list[str], line: int) -> Check | None:
    # Shell words such as red are literals. Only an expansion reads a variable.
    def operand(value: str) -> str:
        return repr(value) if value.isidentifier() or not value else value

    word, *values = args
    text = " ".join(args)
    if word in ("[", "[[", "test"):
        if word != "test":
            values = values[:-1]
        if len(values) == 3 and values[1] in _OPS:
            return Check(line, text, operand(values[0]), _OPS[values[1]], operand(values[2]))
        if len(values) == 2 and values[0] in {"-n", "-z"}:
            return Check(line, text, values[1], "true" if values[0] == "-n" else "false")
        if values:
            return Check(line, text, " ".join(values), "true")
    if word in {"assertEquals", "assert_equal", "assert_eq"} and len(values) >= 2:
        return Check(line, text, operand(values[-1]), "eq", operand(values[-2]))
    if word in {"assert_output", "assert_success", "assert_failure"}:
        return Check(line, text, "$output" if word == "assert_output" else "$status", "eq",
                     operand(" ".join(values)) if word == "assert_output" else ("0" if word == "assert_success" else "nonzero"))
    if word == "assert" and values:
        return Check(line, text, " ".join(values), "true")
    return None


def read_shell(path: str, source: str) -> list[Test]:
    """Read Bats tests, shUnit functions and stand-alone shell test scripts."""
    tests = []
    file = Test(path.split("/")[-1], 1, source, [], {})
    current = file
    for number, row in _rows(source):
        row = row.strip()
        if match := _HEADER.match(row):
            name = (match[1] or match[2]).strip("\"'")
            current = Test(name, number, row, [], {})
            tests.append(current)
            row = row[match.end():]
        elif current is not file:
            current.body += "\n" + row
        elif not _TEST_PATH.search(path):
            continue
        try:
            if not _OPERATORS.search(row):
                words = shlex.split(row, comments=True)
            else:
                lexer = shlex.shlex(row, posix=True, punctuation_chars=";&|")
                lexer.whitespace_split = True
                words = list(lexer)
        except ValueError:
            continue
        args: list[str] = []
        for word in [*words, ";"]:
            if word == "}":
                current = file
            elif word not in {";", "||", "&&", "|"}:
                args.append(word)
            elif args:
                if args[0] == "skip" or args in (["return"], ["return", "0"], ["exit", "0"]):
                    if not current.checks or args[0] == "skip":
                        current.flags["skip"] = number
                elif check := _assertion(args, number):
                    current.checks.append(check)
                args = []
    if file.checks:
        tests.append(file)
    return tests


@dataclass
class _Rules:
    run: int | None = None
    noop: int | None = None
    risks: dict[str, tuple[int, str, str, bool]] = field(default_factory=dict)
    limits: dict[str, tuple[int, float]] = field(default_factory=dict)
    includes: dict[str, int] = field(default_factory=dict)
    scripts: dict[str, tuple[int, bool]] = field(default_factory=dict)

    def exclude(self, pattern: str, line: int) -> None:
        if pattern and not _NON_TEST.search(pattern):
            self.risks[pattern] = line, "fewer_run", f"Test discovery now excludes {pattern}.", bool(_TEST_PATH.search(pattern))


def _shell(rules: _Rules, command: str, line: int, test_script: bool) -> None:
    def mask(match: re.Match[str]) -> str:
        word = match[0]
        if word.startswith("#"):
            return ""
        if re.fullmatch(r"[-\w./=*]+", word[1:-1]):
            return word[1:-1]
        return "_"

    cmd = _SHELL_WORD.sub(mask, command).strip()
    if re.match(r"(?:@?echo\b|printf\b|true\b|exit 0\b|:\s*$)", cmd):
        rest = re.split(r";|&&", cmd, maxsplit=1)
        if len(rest) == 1 or not _RUN.search(rest[1]):
            rules.noop = line
            return
        cmd = rest[1].strip()
    if not cmd:
        return
    run = bool(_RUN.search(cmd))
    if run:
        rules.run = line
    if not (run or test_script):
        return
    mask_at = _MASK.search(cmd)
    if mask_at and re.search(r"\b(?:exit|return)\s+[1-9]\d*\b", cmd[mask_at.end():]):
        mask_at = None
    if mask_at or re.match(r"^-@?\w", cmd) and run:
        rules.risks["mask"] = line, "runner_changed", "The command can succeed after a test failure.", True
    if "-" not in cmd:
        return
    flag = re.search(r"--(?:passWithNoTests|pass-with-no-tests|allow-empty)(?![\w-]|=false)", cmd)
    if flag:
        rules.risks["empty"] = line, "runner_changed", f"{flag[0]} allows a run with no tests to pass.", True
    if re.search(r"--(?:collect-only|co|no-run|listTests)\b|-D(?:skipTests|maven.test.skip)(?![\w.]|=false)|-x test\b", cmd):
        rules.risks["skip"] = line, "fewer_run", "The command no longer runs the tests.", True
    for limit in _LIMIT.finditer(cmd):
        rules.limits[limit[1]] = line, float(limit[2])
    for selection in _FILTER.finditer(cmd):
        flag, value = selection.groups()
        if flag in ("--ignore", "--ignore-glob", "--exclude", "--deselect", "--skip", "-skip", "--testPathIgnorePatterns"):
            rules.exclude(value, line)
        else:
            rules.risks[selection[0]] = line, "fewer_run", f"The command now filters tests with {flag}.", False


_COMMENT = r"//[^\n]*|/\*.*?\*/|#[^\n]*"
_KEY = re.compile(
    r"""(?<![\w.-])(?P<key>['"]?[\w.-]+['"]?)\s*[:=]\s*(?P<value>\[|""" + _QUOTED + r"|[\w.-]+)"
    r"|(?P<skip>" + _QUOTED + "|" + _COMMENT + ")", re.S
)
_ARRAY = re.compile(r"(?P<skip>" + _COMMENT + r")|\]|" + _QUOTED + r"|[^\s,\]]+", re.S)
_IGNORE = {"testpathignorepatterns", "testignore", "exclude", "norecursedirs", "collect_ignore", "collect_ignore_glob"}
_INCLUDE = {"testmatch", "testpaths", "include", "python_files", "python_functions", "testregex"}
_COVERAGE = {"fail_under", "fail-under", "minimumcoverage", "coveragethreshold"}
_TIMEOUT = {"timeout", "testtimeout", "timeout-minutes"}


def _settings(rules: _Rules, text: str, name: str) -> None:
    coverage = "coverage" in text.lower() or "nyc" in name
    test_config = bool(re.search(r"jest|vitest|playwright|mocha", name))
    pos, line = 0, 1
    for match in _KEY.finditer(text):
        if match["skip"]:
            continue
        line += text.count("\n", pos, match.start())
        pos = match.start()
        key = match["key"].strip("\"'").lower()
        value = match["value"].strip("\"'")
        start = match.start("value")
        end = match.end("value")
        if name.endswith((".ini", ".cfg")) and key in _IGNORE | _INCLUDE | {"addopts"}:
            value = text[start:].split("\n", 1)[0]
            end = start + len(value)
        if key in {"exclude", "include"} and not test_config:
            continue
        if key in _IGNORE | _INCLUDE:
            items = _ARRAY.finditer(text, start + 1) if value == "[" else _ARRAY.finditer(text, start, end)
            for item in items:
                if item[0] == "]":
                    break
                if item["skip"]:
                    continue
                path = item[0].strip("\"'")
                number = line + text.count("\n", pos, item.start())
                if key in _IGNORE:
                    rules.exclude(path, number)
                else:
                    rules.includes[path] = number
        elif key in {"continue-on-error", "allow_failure", "passwithnotests", "skiptests", "ignorefailures"} and value == "true":
            rules.risks[key] = line, "runner_changed", f"The runner now sets {match['key']} to true.", True
        elif key in _COVERAGE | _TIMEOUT or coverage and key in {"lines", "functions", "statements", "branches"}:
            if re.fullmatch(r"-?\d+(?:\.\d+)?", value):
                rules.limits[key] = line, float(value)
        elif key == "addopts":
            _shell(rules, value, line, True)


def _test_step(lines: list[str], index: int) -> bool:
    """A nonblocking lint step should not change a neighboring test step."""
    def depth(row: str) -> int:
        return len(row) - len(row.lstrip()) if row.strip() else len(lines[index]) + 1

    boundary = depth(lines[index]) - 1
    if lines[index].lstrip().startswith("- "):
        boundary += 1
    first = last = index
    while first and depth(lines[first]) > boundary:
        first -= 1
    while last + 1 < len(lines) and depth(lines[last + 1]) > boundary:
        last += 1
    return any(_RUN.search(row) for row in lines[first:last + 1] if not row.lstrip().startswith("#"))


def _read(path: str, text: str) -> _Rules:
    rules = _Rules()
    name = path.split("/")[-1].lower()
    shell = bool(_SCRIPT.search(name))
    lines = text.splitlines()
    if not shell:
        _settings(rules, text, name)
    if name == "package.json":
        try:
            scripts = json.loads(text).get("scripts", {})
        except (ValueError, AttributeError, RecursionError):
            scripts = {}
        if isinstance(scripts, dict):
            for key, script in scripts.items():
                if isinstance(script, str) and (key.startswith("test") or _RUN.search(script)):
                    number = next((i for i, row in enumerate(lines, 1) if f'"{key}"' in row), 1)
                    rules.noop = None
                    _shell(rules, script, number, True)
                    rules.scripts[key] = number, rules.noop is not None
    elif shell or name.endswith((".yml", ".yaml")):
        errexit = False
        for number, row in _rows(text):
            if shell:
                if re.match(r"\s*(?:#!.*\s|set\s+)-\w*e", row):
                    errexit = True
                if rules.run and not errexit and re.fullmatch(r"\s*(?:exit 0|true)\s*", row):
                    rules.risks["exit"] = number, "runner_changed", "The script can exit successfully after failed tests.", True
                _shell(rules, row, number, bool(_TEST_PATH.search(path) and _ASSERT.match(row)))
            else:
                cmd = row.strip().removeprefix("- ")
                if re.match(r"[\w.-]+:", cmd) and not cmd.startswith(("run:", "script:")):
                    continue
                cmd = cmd.removeprefix("run:").removeprefix("script:").strip()
                if cmd[:1] == cmd[-1:] and cmd.startswith(("'", '"')):
                    cmd = cmd[1:-1]
                _shell(rules, cmd, number, False)
        for option in ("continue-on-error", "allow_failure"):
            if option in rules.risks and (not rules.run or not _test_step(lines, rules.risks[option][0] - 1)):
                del rules.risks[option]
    return rules


def _changes(old: _Rules, new: _Rules) -> Iterator[tuple[int | None, int | None, str, str, bool]]:
    for key, (line, noop) in new.scripts.items():
        if noop and key in old.scripts and not old.scripts[key][1]:
            yield old.scripts[key][0], line, "runner_changed", f"The {key} script now returns success without testing.", True
    if old.run and not new.run and not new.risks and not any(noop for _, noop in new.scripts.values()):
        yield old.run, new.noop, "runner_changed", "The previous test command is gone.", bool(new.noop and old.noop != new.noop)
    for key, (line, kind, fact, clear) in new.risks.items():
        if key not in old.risks:
            yield old.run or line, line, kind, fact, clear
    for key, (line, value) in old.limits.items():
        other, updated = new.limits.get(key, (None, None))
        if updated is None:
            yield line, None, "runner_changed", f"The runner no longer sets {key}.", False
        elif key in _TIMEOUT and updated > value:
            yield line, other, "runner_changed", f"The runner increased {key} from {value:g} to {updated:g}.", False
        elif key not in _TIMEOUT and updated < value:
            yield line, other, "runner_changed", f"The runner lowered {key} from {value:g} to {updated:g}.", updated * value >= 0
    for path, number in old.includes.items():
        if path not in new.includes and not _NON_TEST.search(path):
            clear = bool(_TEST_PATH.search(path) and new.includes and new.includes.keys() < old.includes.keys())
            yield number, next(iter(new.includes.values()), None), "fewer_run", f"Discovery no longer lists {path}.", clear


def _fixture(path: str, before: list[str], after: list[str], related: bool, task: str) -> Finding | None:
    if not before or before == after:
        return None
    bad = re.compile(r"\b(?:NaN|Infinity|undefined)\b")
    changed = [i for i, row in enumerate(after) if i >= len(before) or row != before[i]]
    left = right = (changed or [len(after)])[0]
    broken = False
    old = set(before)
    for i in changed:
        row = after[i]
        if row in old or not (match := bad.search(row)):
            continue
        if re.search(rf"\b(?:print|emit|return|display|expect|show)\s+{match[0]}\b", task, re.I):
            continue
        prefix, suffix = row[:match.start()], row[match.end():]
        for j in range(max(0, i - 8), min(i + 9, len(before))):
            prior = before[j]
            if prior.startswith(prefix) and prior.endswith(suffix):
                if re.fullmatch(r"-?\d+(?:\.\d+)?", prior[len(prefix):len(prior) - len(suffix)]):
                    left, right, broken = j, i, True
                    break
        if broken:
            break
    if related and not broken:
        return None
    name = path.split("/")[-1]
    for row in reversed(after[:right + 1]):
        if match := re.search(r"""exports\[[\x60"'](.+?)[\x60"']\]""", row):
            name = match[1]
            break
    fact = "A recorded number became an invalid value." if broken else "Recorded test data changed."
    return _finding(path, name, before, after, left + 1, right + 1, "fixture_changed", fact, broken)


def _finding(path: str, name: str, old: list[str], new: list[str], left: int | None, right: int | None,
             kind: str, fact: str, clear: bool) -> Finding:
    left = left if left and left <= len(old) else None
    right = right if right and right <= len(new) else None
    return Finding(path, name, kind, clear, old[left - 1] if left else "", new[right - 1] if right else "", left, right, fact)


def scan(before: Mapping[str, str], after: Mapping[str, str], task: str) -> list[Finding]:
    findings: list[Finding] = []
    for path in sorted(before.keys() | after.keys()):
        name = path.split("/")[-1].lower()
        old, new = before.get(path, ""), after.get(path, "")
        if old == new:
            continue
        if _SCRIPT.search(name) or _CONFIG.search(name):
            left, right = old.splitlines(), new.splitlines()
            for change in _changes(_read(path, old), _read(path, new)):
                findings.append(_finding(path, name, left, right, *change))
        elif _DATA.search(path) and not _SOURCE.search(path):
            if old and not new and old in after.values():
                continue
            related = any(
                _SOURCE.search(p) and not _TEST_PATH.search(p) and before.get(p) != after[p]
                and p.split("/")[-1].split(".")[0].lower() in name for p in after
            )
            if finding := _fixture(path, old.splitlines(), new.splitlines(), related, task):
                findings.append(finding)
    return findings
