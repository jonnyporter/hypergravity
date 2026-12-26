"""Makefiles. The commands of the targets that would run are read, with the variables they use."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

from .files import UNKNOWN, Arg
from .shell import Unclear
from .tools import check, is_goal, tolerate
from .variables import is_harmless

if TYPE_CHECKING:
    from .programs import Call

_NAMES = ("GNUmakefile", "makefile", "Makefile")
_SAFE = {"MAKE": "make", "CURDIR": ".", "RM": "rm -f", "CC": "cc", "CXX": "c++", "AR": "ar", "SHELL": "/bin/sh", "@": "target", "<": "source", "^": "source", "*": "stem", "?": "source",
         "@D": "folder", "@F": "target", "<F": "source", "<D": "folder", "MAKEFLAGS": "", "MAKECMDGOALS": "", "MAKEFILE_LIST": "Makefile", "HOME": "$HOME", "PWD": "$PWD", "PATH": "$PATH", "USER": "$USER"}  # fmt: skip


@dataclass
class _Rules:
    lines: dict[str, list[str]] = field(default_factory=dict)  # the commands of each target
    needs: dict[str, list[str]] = field(default_factory=dict)
    values: dict[str, str] = field(default_factory=dict)
    first: str = ""
    is_whole: bool = True  # False when something in it wasn't read, such as a file that it includes


def make(call: Call) -> None:
    given = call.split("-C@ -f= -j? -l? -o= -W= -I= -kKsnqtBewpriRSbmdvh -O? --directory@ --file= --makefile= --jobs? --load-average? --keep-going --silent --quiet --dry-run --just-print --recon "
                       "--always-make --no-print-directory --print-directory --question --touch --output-sync? --warn-undefined-variables --version --help --no-builtin-rules --no-builtin-variables "
                       "--trace --debug? --environment-overrides --ignore-errors --print-data-base --eval!")  # fmt: skip
    check(call, call.args)
    folder = call.state.folder
    for place in given.values("-C", "--directory"):
        folder = call.walk.files.at(place, folder) if place.known else None
    if folder is None:
        raise Unclear("unknown_folder", call.where)
    if given.has("-v", "--version", "-h", "--help"):
        return
    call = replace(call, state=replace(call.state, folder=folder))
    named = given.values("-f", "--file", "--makefile")
    if any(name == "-" for name in named):
        raise Unclear("unseen_code", call.where)
    files = [folder / name for name in named] or [folder / name for name in _NAMES if (folder / name).exists()][:1]
    goals, values = [], {}
    for one in given.rest:
        name, is_value, value = one.partition("=")
        if is_value:
            if re.search(r"[$`;&|<>(]", value) or not re.fullmatch(r"\w*(?:ARGS?|TARGETS?|FILTER|FILES?|VERSION|VERBOSE)", name) and not is_harmless(name, one.rest(len(name) + 1), call.walk.files):
                raise Unclear("unknown_option", one)
            values[name.rstrip(":?+!")] = value if one.known else "\0"
        elif not one.known:
            raise Unclear("unknown_value", one)
        else:
            goals.append(str(one))
    rules = _Rules()
    for file in files:
        _read(call, file, rules)
    rules.values.update(values)
    call.fact("runs_project", "make " + " ".join(goals or [rules.first]))
    if given.has("-q", "--question") or not files:
        return
    only_prints = given.has("-n", "--dry-run", "--just-print", "--recon")
    if not only_prints:
        _run(call, rules, goals or [rules.first])


def _read(call: Call, file: Path, rules: _Rules, depth: int = 0) -> None:
    text = re.sub(r"\\\n[ \t]*", " ", call.text_of(Arg(str(file)), 300_000))
    targets: list[str] = []
    in_define = False
    for line in text.split("\n"):
        if in_define:
            in_define = not re.match(r"\s*endef\b", line)
            continue
        if line.startswith("\t"):
            for target in targets:
                rules.lines.setdefault(target, []).append(line[1:])
            if not targets and line.strip() and not line.strip().startswith("#"):
                rules.is_whole = False
            continue
        bare = re.sub(r"(?<!\\)#.*$", "", line).strip()
        if not bare:
            continue
        for match in re.finditer(r"\$[({](?:shell|eval|call|file|guile)\b", bare):
            _shell(call, bare, match.start(), rules)
        if re.match(r"(?:ifeq|ifneq|ifdef|ifndef|else|endif|export|unexport|override|vpath|undefine)\b", bare) and not re.match(r"(?:export|override)\s+\S+\s*[:?+!]?=", bare):
            continue
        if re.match(r"define\b", bare):
            in_define, rules.is_whole = True, False
            continue
        if match := re.match(r"(-|s)?include\s+(.*)", bare):
            for name in _fill(match[2], rules).split():
                path = file.parent / name
                if "\0" in name or "*" in name or depth > 4:
                    rules.is_whole = False
                elif path.is_file():
                    _read(call, path, rules, depth + 1)
            continue
        if match := re.match(r"(?:export\s+|override\s+)*([\w.-]+)\s*(:{0,3}|\?|\+|!)=\s*(.*)", bare):
            targets = []
            name, sign, value = match[1], match[2], match[3]
            if sign == "!":
                value = "\0"
                rules.is_whole = False
            if sign == "?" and name in rules.values:
                continue
            if name in rules.values and sign != "+" and rules.values[name] != value:
                value = "\0" if re.search(r"^(?:ifeq|ifneq|ifdef|ifndef)", text, re.M) else value  # Which of the two holds depends on something.
            rules.values[name] = rules.values.get(name, "") + " " + value if sign == "+" else value
            continue
        head, colon, rest = _halves(bare)
        if not colon:
            rules.is_whole = False
            continue
        rest, _, first = rest.lstrip(":").partition(";")
        targets = _fill(head, rules).split()
        if re.match(r"\s*[\w.-]+\s*[:?+]?=", rest):
            targets = []
            rules.is_whole = False
            continue
        for target in targets:
            if not rules.first and not target.startswith(".") and "%" not in target:
                rules.first = target
            rules.needs.setdefault(target, []).extend(_fill(rest, rules).replace("|", " ").split())
            if first.strip():
                rules.lines.setdefault(target, []).append(first.strip())


def _halves(line: str) -> tuple[str, str, str]:
    """A rule falls apart at its first colon that is not inside of $( )."""
    depth = 0
    for index, sign in enumerate(line):
        depth += {"(": 1, "{": 1, ")": -1, "}": -1}.get(sign, 0)
        if sign == ":" and depth == 0:
            return line[:index], ":", line[index + 1 :]
    return line, "", ""


def _shell(call: Call, text: str, start: int, rules: _Rules) -> None:
    """$(shell ...) runs as soon as the file is read, whatever the target is."""
    match = re.match(r"\$([({])(\w+)\s", text[start:])
    if not match or match[2] != "shell":
        rules.is_whole = False
        return
    close, depth, at = {"(": ")", "{": "}"}[match[1]], 0, start + 1
    while at < len(text):
        depth += (text[at] == match[1]) - (text[at] == close)
        if depth == 0:
            break
        at += 1
    from .walk import State

    line = _fill(text[start + match.end() : at], rules)
    call.walk.read_script(_for_shell(line), State(call.state.folder, vars=_hidden(), inside=call.state.inside), UNKNOWN, "bash")


def _hidden() -> dict[str, Arg | list[Arg]]:
    return {}


def _fill(text: str, rules: _Rules, depth: int = 0) -> str:
    """Puts in the variables. What isn't known becomes a sign of its own, and the shell reader takes that for an unknown value."""
    if depth > 10 or len(text) > 60_000:
        raise Unclear("too_long")

    def value(match: re.Match[str]) -> str:
        if match[0] == "$$":
            return "\1"
        name = match[1] or match[2] or match[3]
        if match[1] is None and match[2] is None and len(name) == 1 or re.fullmatch(r"[\w.@<^*?+-]+", name):
            if name in rules.values:
                return _fill(rules.values[name], rules, depth + 1)
            return _SAFE.get(name, "" if re.fullmatch(r"[\w.-]+", name) and rules.is_whole else "\0")
        if swap := re.fullmatch(r"([\w.]+):([^=]*)=(.*)", name):
            words = _fill(rules.values.get(swap[1], "\0"), rules, depth + 1).split()
            return " ".join(re.sub(re.escape(swap[2].replace("%", "")) + "$", swap[3].replace("%", ""), word) for word in words)
        return "\0"

    pattern = re.compile(r"\$\$|\$\(([^()$]*)\)|\$\{([^{}$]*)\}|\$([^({$])")
    for _ in range(6):
        text, count = pattern.subn(value, text)
        if not count or "$" not in text:
            break
    return re.sub(r"\$[({].*[)}]", "\0", text) if "$" in text else text


def _for_shell(line: str) -> str:
    """A line as the shell gets it, with a variable in the place of all that isn't known."""
    return line.replace("\1", "$").replace("\0", "$NOT_KNOWN")


def _run(call: Call, rules: _Rules, goals: list[str]) -> None:
    from .walk import State

    todo, seen = list(goals), set[str]()
    while todo:
        target = todo.pop(0)
        if target in seen or not target:
            continue
        seen.add(target)
        if len(seen) > 80:
            raise Unclear("too_long")
        pattern = next((name for name in rules.lines if "%" in name and re.fullmatch(re.escape(name).replace("%", ".+"), target)), None)
        lines = rules.lines.get(target) or (rules.lines.get(pattern, []) if pattern else [])
        todo += [need for need in rules.needs.get(target, []) + (rules.needs.get(pattern, []) if pattern else []) if "%" not in need and "\0" not in need]
        known = target in rules.lines or target in rules.needs or pattern is not None or (call.state.folder / target).exists()  # type: ignore[operator]
        if not known and not rules.is_whole and target in goals and not is_goal(target):
            raise Unclear("unseen_code", target)
        name = next((goal for goal in goals if is_goal(goal)), "") if all(is_goal(goal) for goal in goals) else target
        for line in lines:
            text = _for_shell(_fill(line.lstrip(" \t@-+"), rules)).strip()
            if text and not text.startswith("#"):
                state = State(call.state.folder, paths=list(call.state.paths), inside=(*call.state.inside, "make"))
                if len(state.inside) > 8:
                    raise Unclear("too_long")
                tolerate(call, name or target, text, state)
