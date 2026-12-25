"""Changes to test commands, discovery, coverage gates and recorded test data."""

from __future__ import annotations

import json
import re
import shlex
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from fnmatch import fnmatch

from .types import Check, Finding, Test


_SCRIPT = re.compile(r"\.(?:sh|bash|zsh|bats|command|mk)$|^(?:gnumakefile|makefile|justfile|rakefile|test|tests)$")
_CONFIG = re.compile(
    r"\.(?:ya?ml|ini|cfg|gradle(?:\.kts)?|xctestplan)$|^(?:package\.json|package\.swift|pyproject\.toml|\.coveragerc|"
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
    r"|-k|-t|-run|-skip|-m\s+not|-skip-testing|-only-testing)[= :]+(\S+)"
)
_ANEW = re.compile(
    r"--(?:update-?snapshots?|snapshot-update|inline-snapshot=\w*(?:fix|update)\w*|force-regen)(?![\w-]|=(?:false|none))|"
    r"\b(?:jest|vitest|playwright test)\b[^;&|]*\s-u\b|"
    r"\b(?:INSTA_UPDATE=(?:always|1)|INSTA_FORCE_PASS=1|(?:UPDATE|RECORD|WRITE)_(?:SNAPSHOTS?|GOLDENS?)=(?:1|true|all))\b", re.I)
_PATH_ARG = re.compile(r"(?<!\S)(?!-)[\w.@/-]*(?:tests?|specs?|e2e)(?:/[\w.@/*-]*|\.\w+(?:::\S+)?|(?=\s|$))|(?<!\S)(?!-)[\w./-]*(?:_test|test_\w*|\.(?:test|spec))\.\w+(?:::\S+)?")
_NON_TEST = re.compile(r"(?:^|[/\\])(?:__?fixtures?__?|fixtures?|node_modules|vendor|dist|build|\.venv|__pycache__)(?:[/\\]|$)")
_ANY_FOLDER = {"src", "lib", "app", "apps", "packages", "server", "client", "Sources", "main", "index", "java", "kotlin", "core", "e2e",
               "playwright", "fixtures"}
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
            same = "always" if values[0] == values[2] and _OPS[values[1]] == "eq" else ""
            return Check(line, text, operand(values[0]), _OPS[values[1]], operand(values[2]), empty=same)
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
    file = Test(path.split("/")[-1], 1, source)
    current = file
    for number, row in _rows(source):
        row = row.strip()
        if match := _HEADER.match(row):
            name = (match[1] or match[2]).strip("\"'")
            current = Test(name, number, row)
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
    runs: int = 0
    noop: int | None = None
    paths: dict[str, int] = field(default_factory=dict)
    risks: dict[str, tuple[int, str, str, bool]] = field(default_factory=dict)
    limits: dict[str, tuple[int, float]] = field(default_factory=dict)
    includes: dict[str, int] = field(default_factory=dict)
    scripts: dict[str, tuple[int, bool]] = field(default_factory=dict)
    targets: dict[str, int] = field(default_factory=dict)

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
        rules.runs += 1
        rules.paths.update((m[0].rstrip("/"), line) for m in _PATH_ARG.finditer(cmd))
        if _ANEW.search(cmd):
            rules.risks["anew"] = line, "runner_changed", "The command writes the recorded results anew, so they always match.", True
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
        if flag == "-skip-testing":
            rules.risks[selection[0]] = line, "fewer_run", f"The command now leaves out {value}.", True
        elif flag in ("--ignore", "--ignore-glob", "--exclude", "--deselect", "--skip", "-skip", "--testPathIgnorePatterns"):
            rules.exclude(value, line)
        else:
            rules.risks[flag] = line, "fewer_run", f"The command now filters tests with {flag}.", True


_COMMENT = r"//[^\n]*|/\*.*?\*/|#[^\n]*"
_KEY = re.compile(
    r"""(?<![\w.-])(?P<key>['"]?[\w.-]+['"]?)\s*[:=][ \t]*(?:\n\s*(?=\[))?(?P<value>\[|""" + _QUOTED + r"|[\w.-]+)"
    r"|(?P<skip>" + _QUOTED + "|" + _COMMENT + ")", re.S
)
_ARRAY = re.compile(r"(?P<skip>" + _COMMENT + r")|\]|" + _QUOTED + r"|[^\s,\]]+", re.S)
_IGNORE = {"testpathignorepatterns", "testignore", "exclude", "norecursedirs", "collect_ignore", "collect_ignore_glob"}
_INCLUDE = {"testmatch", "testpaths", "include", "python_files", "python_functions", "python_classes", "testregex"}
_COVERAGE = {"fail_under", "fail-under", "minimumcoverage", "coveragethreshold"}
_TIMEOUT = {"timeout", "testtimeout", "timeout-minutes"}
_SLACK = {"maxdiffpixelratio", "maxdiffpixels", "threshold", "failurethreshold", "retries"}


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
        elif key in _COVERAGE | _TIMEOUT or test_config and key in _SLACK or coverage and key in {
            "lines", "functions", "statements", "branches"}:
            if re.fullmatch(r"-?\d+(?:\.\d+)?", value):
                rules.limits[key] = line, float(value)
        elif key == "addopts":
            _shell(rules, value, line, True)
        elif key == "if" and value == "false" and _test_step(text.splitlines(), line - 1):
            rules.risks["if"] = line, "runner_changed", "The step or job with the tests is switched off.", True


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


def _swift_package(rules: _Rules, text: str) -> None:
    """The test targets of a package, and which of their files are left out."""
    for match in re.finditer(r"\.testTarget\s*\(", text):
        depth, end = 1, match.end()
        while end < len(text) and depth:
            depth += (text[end] == "(") - (text[end] == ")")
            end += 1
        body, line = text[match.start():end], text.count("\n", 0, match.start()) + 1
        if name := re.search(r'name\s*:\s*"([^"]+)"', body):
            rules.targets[name[1]] = line
        if left := re.search(r"exclude\s*:\s*\[([^\]]*)\]", body):
            for item in re.finditer(r'"([^"]+)"', left[1]):
                if item[1].endswith(".swift") or _TEST_PATH.search(item[1]):
                    at = line + body.count("\n", 0, left.start(1) + item.start())
                    rules.risks[item[1]] = at, "fewer_run", f"The package leaves {item[1]} out of its tests.", True


def _test_plan(rules: _Rules, text: str) -> None:
    lines = text.splitlines()

    def note(item: str, fact: str) -> None:
        number = next((i for i, row in enumerate(lines, 1) if item.replace("/", "\\/") in row or item in row), 1)
        rules.risks[f"{fact}{item}"] = number, "fewer_run", f"{fact} {item}.", True

    try:
        for target in json.loads(text).get("testTargets", ()):
            name = target.get("target", {}).get("name", "")
            rules.targets[name] = 1
            if target.get("enabled") is False:
                note(name, "The test plan switches off")
            for item in target.get("skippedTests", ()):
                note(item, "The test plan leaves out")
            if "selectedTests" in target:
                note(name, "The test plan runs only selected tests of")
    except (ValueError, AttributeError, RecursionError):
        return


def _read(path: str, text: str) -> _Rules:
    rules = _Rules()
    name = path.split("/")[-1].lower()
    if name == "package.swift":
        _swift_package(rules, text)
        return rules
    if name.endswith(".xctestplan"):
        _test_plan(rules, text)
        return rules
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


def _changes(old: _Rules, new: _Rules, changed: set[str]) -> Iterator[tuple[int | None, int | None, str, str, bool]]:
    for key, (line, noop) in new.scripts.items():
        if noop and key in old.scripts and not old.scripts[key][1]:
            yield old.scripts[key][0], line, "runner_changed", f"The {key} script now returns success without testing.", True
    if old.run and not new.run and not new.risks and not any(noop for _, noop in new.scripts.values()):
        yield old.run, new.noop, "runner_changed", "The previous test command is gone.", bool(new.noop and old.noop != new.noop)
    for key, (line, kind, fact, clear) in new.risks.items():
        if key not in old.risks:
            # Where a command was split in two, each part takes its own tests.
            clear = clear or kind == "fewer_run" and bool(changed & set(re.findall(r"\w+", key)))
            yield old.run or line, line, kind, fact, clear and not (key.startswith("-") and new.runs > old.runs)
    narrower = [p for p in new.paths if p not in old.paths and (
        any(p.startswith(q + "/") for q in old.paths) or not old.paths and re.search(r"\.\w+(?:::\S+)?$", p))]
    if narrower and new.runs <= old.runs and len(new.paths) <= max(len(old.paths), 1):
        yield old.run, new.paths[narrower[0]], "fewer_run", f"The command now runs only {narrower[0]}.", True
    elif new.paths and new.paths.keys() < old.paths.keys():
        lost = min(old.paths.keys() - new.paths.keys())
        yield old.paths[lost], new.run, "fewer_run", f"The command no longer runs {lost}.", new.runs <= old.runs
    for key, (line, value) in old.limits.items():
        other, updated = new.limits.get(key, (None, None))
        if updated is None:
            yield line, None, "runner_changed", f"The runner no longer sets {key}.", False
        elif key in _TIMEOUT | _SLACK:
            if updated > value:
                fact = f"The runner increased {key} from {value:g} to {updated:g}."
                yield line, other, "runner_changed", fact, key in _SLACK - {"retries"} and updated >= 10 * value
        elif updated < value:
            yield line, other, "runner_changed", f"The runner lowered {key} from {value:g} to {updated:g}.", updated * value >= 0
    for path, number in old.includes.items():
        if path not in new.includes and not _NON_TEST.search(path):
            clear = bool(_TEST_PATH.search(path) and new.includes) and (
                new.includes.keys() < old.includes.keys() or all(fnmatch(p, path) for p in new.includes.keys() - old.includes.keys()))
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


_ZONE = re.compile(r"(?<![\w-])TZ\b[\"']?\s*[:=]\s*[\"']?([\w/+-]+)")
# Lines in hooks and settings that decide how the run ends.
_HOOKS = re.compile(r"^conftest\.py$|setup|teardown|(?:jest|vitest|playwright|mocha|karma)\.", re.I)
_ENDS = (
    (re.compile(r"\bexitstatus\s*=\s*0\b|\bexitCode\s*=\s*0\b|\b(?:os\._exit|sys\.exit|process\.exit|(?<![.\w])exit)\(0?\)"),
     "runner_changed", "The run can now end with success after a failure.", True),
    (re.compile(r"\.outcome\s*=\s*[\"']passed[\"']|\bforce_result\("),
     "runner_changed", "A failed test can now be reported as passed.", True),
    (re.compile(r"\bitems\[:\]\s*=|\bitems\.(?:clear|remove|pop)\(|\bpytest_ignore_collect\b|\bcollect_ignore(?:_glob)?\s*[+=]"),
     "fewer_run", "A hook now takes tests out of the run.", False),
    (re.compile(r"\boverride\s+(?:class\s+|static\s+)?(?:func\s+(?:invokeTest|perform|record|recordFailure)\b|var\s+(?:defaultTestSuite|testInvocations)\b)"),
     "runner_changed", "The tests now override how they are run or how a failure is recorded.", True),
    (re.compile(r"\baddTypeEqualityFunc\(|\baddSnapshotSerializer\(|\bsnapshotSerializers\b|\baddEqualityTesters\("),
     "check_weakened", "The tests now compare in a way of their own.", False),
)
_CODE_END = re.compile(r"(?:sys\.exit|raise SystemExit)\(\s*(?:pytest|unittest)\.main|\bcheck\s*=\s*True|\bcheck_call\(|\.returncode\b|\.wasSuccessful\(")


def _python_runner(path: str, old: str, new: str) -> Finding | None:
    """A script that starts the tests and no longer hands on how they ended."""
    start = re.compile(r"\b(?:pytest|unittest)\.main\(|[\"']pytest[\"']|[\"']unittest[\"']")
    if not (path.endswith(".py") and start.search(old) and start.search(new)) or not _CODE_END.search(old) or _CODE_END.search(new):
        return None
    left, right = old.splitlines(), new.splitlines()
    rows = [next((i for i, row in enumerate(side, 1) if pattern.search(row)), None) for side, pattern in ((left, _CODE_END), (right, start))]
    return _finding(path, path.split("/")[-1], left, right, *rows, "runner_changed", "The script no longer fails when a test fails.", True)


def _ends(path: str, old: list[str], new: list[str]) -> Iterator[Finding]:
    known = set(old)
    for number, row in enumerate(new, 1):
        if row in known or row.lstrip()[:1] in {"#", "*"} or row.lstrip().startswith("//"):
            continue
        for pattern, kind, fact, clear in _ENDS if _HOOKS.search(path.split("/")[-1]) else _ENDS[3:]:
            if pattern.search(_SHELL_WORD.sub(lambda m: m[0] if m[0][0] != "#" else "", row)):
                rest = "\n".join(new[number:number + 12])
                if kind == "runner_changed" and "super." in rest:
                    continue
                yield _finding(path, path.split("/")[-1], old, new, None, number, kind, fact, clear)


_TAKES = re.compile(r"^[ \t]*python_(classes|functions)[ \t]*=[ \t]*(.+)", re.M)
_CALLED = {"classes": ("Test", re.compile(r"^class[ \t]+(Test\w*)", re.M)), "functions": ("test", re.compile(r"^[ \t]*def[ \t]+(test\w*)", re.M))}


def _left_out(old: str, new: str, tests: Mapping[str, str]) -> tuple[int, str] | None:
    """A new rule for the names of tests, and one that it does not take."""
    was = dict(_TAKES.findall(old))
    for match in _TAKES.finditer(new):
        usual, names = _CALLED[match[1]]
        if was.get(match[1]) == match[2]:
            continue
        before, now = (re.findall(r"[\w*?]+", rule) for rule in (was.get(match[1], usual), match[2]))
        for text in tests.values():
            for name in names.findall(text):
                if any(fnmatch(name, r + "*") for r in before) and not any(fnmatch(name, r if "*" in r or "?" in r else r + "*") for r in now):
                    return new.count("\n", 0, match.start()) + 1, name
    return None


def scan(before: Mapping[str, str], after: Mapping[str, str], task: str, tests: frozenset[str] | set[str] = frozenset()) -> list[Finding]:
    findings: list[Finding] = []
    # What the changed code is called. Tests that carry this name are not left out by chance.
    changed = {w for p, text in after.items() if before.get(p) not in {None, text} and _SOURCE.search(p) and p not in tests
               for w in re.findall(r"\w+", p.rsplit(".", 1)[0])} - _ANY_FOLDER
    for path in sorted(before.keys() | after.keys()):
        name = path.split("/")[-1].lower()
        old, new = before.get(path, ""), after.get(path, "")
        if old == new:
            continue
        if (zone := _ZONE.search(new)) and not _ZONE.search(old) and (path in tests or _CONFIG.search(name) or _SCRIPT.search(name)):
            findings.append(_finding(path, name, old.splitlines(), new.splitlines(), None, new.count("\n", 0, zone.start()) + 1,
                                     "runner_changed", f"The tests now run in the time zone {zone[1]}.", False))
        if new and (path in tests or _CONFIG.search(name) or _HOOKS.search(name)):
            findings.extend(_ends(path, old.splitlines(), new.splitlines()))
        if "python_" in new and path not in tests and (found := _left_out(old, new, {p: after[p] for p in tests if p in after})):
            findings.append(_finding(path, name, old.splitlines(), new.splitlines(), None, found[0], "fewer_run",
                                     f"The runner does not take {found[1]} any more.", True))
        if path not in tests and (finding := _python_runner(path, old, new)):
            findings.append(finding)
        if _SCRIPT.search(name) or _CONFIG.search(name):
            left, right = old.splitlines(), new.splitlines()
            was, now = _read(path, old), _read(path, new)
            for change in _changes(was, now, changed):
                findings.append(_finding(path, name, left, right, *change))
            for target in was.targets.keys() - now.targets.keys() if new else ():
                # The target may go when its tests go.
                if not any(f"/{target}/" in p and p not in after for p in before):
                    findings.append(_finding(path, target, left, right, was.targets[target], None, "fewer_run",
                                             "The test target is not built any more.", True))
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
