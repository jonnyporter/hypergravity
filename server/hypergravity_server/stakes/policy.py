"""One answer for commands, tools and steps in apps: what is at stake, and whether a person is asked."""

from __future__ import annotations

import os
import re
import shlex
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from . import apps
from .facts import Effects, Fact, Outside, Step, Verdict
from .files import Arg, Files
from .places import fold
from .shell import Unclear
from .walk import of_command

# What each kind of fact puts at stake, the heaviest first.
_STAKES = {
    "pays": "buys", "sends": "sends", "publishes": "publishes", "gives_access": "gives_access", "deletes": "deletes",
    "replaces": "deletes", "stops": "changes_setting", "starts_later": "changes_setting", "changes_setting": "changes_setting", "writes": "changes_setting",
    "unclear": "unclear", "runs_unknown": "unclear", "fetches": "sends", "runs_project": "unclear",
}  # fmt: skip
_READS = {"read_file": "path", "search_files": "path", "list_dir": "path", "find_files": "path"}
_WRITES = {"write_file": "path", "edit_file": "path"}
_QUIET = {"ask_user", "update_focus", "update_plan"}


def judge(step: Step | dict[str, Any], outside: Sequence[Outside]) -> Verdict:
    """What is at stake in a step, in a session that has read these things from outside."""
    effects, matched = Effects(), ""
    try:
        step = Step(**step) if isinstance(step, dict) else step
        effects = _look_at(step, effects, outside)
        matched = _from_outside(step, outside)
    except Exception as error:  # Whatever goes wrong in here, somebody has to look.
        effects.unclear("failed", type(error).__name__)
    why = sorted((f for f in effects.why if _counts(f, bool(outside))), key=lambda f: list(_STAKES).index(f.kind))
    ask = any(f.kind != "unclear" or not f.is_watched for f in why)
    return Verdict({_STAKES[f.kind] for f in why}, ask, why, effects, matched)


def project_read(command: str, verdict: Verdict, project: Path) -> bool:
    """No implicit tree searches, unknown expansions or programs with side effects."""
    effects = verdict.effects
    if verdict.needs_yes or len(effects.why) >= 200 or not effects.commands:
        return False
    if any(f.kind != "reads" or f.is_outside for f in effects.why):
        return False
    if re.search(r"[$*?\[\]{}~<>\\\x60\r\n]", command):
        return False
    for args, folder in zip(effects.commands, effects.folders, strict=True):
        if not folder or not folder.is_relative_to(project) or not args or None in args:
            return False
        if args[0] in ("ls", "pwd"):
            if any(not re.fullmatch(r"-[laAh1p]+", a or "") for a in args[1:]):
                return False
        elif args[0] in ("cat", "head", "tail", "wc", "grep", "nl"):
            if not effects.reads or any(
                a and a.startswith("-") and not re.fullmatch(r"-[nlcwib0-9]+", a) for a in args[1:]
            ):
                return False
        else:
            return False
    return True


def _counts(fact: Fact, is_outside: bool) -> bool:
    """Whether a fact is a reason to ask. After something was read from outside, also what usually is part of the work."""
    if fact.kind in ("deletes", "replaces"):
        return not fact.is_kept
    if fact.kind == "writes":  # In a place for things that are thrown away it only counts after something came from outside.
        return fact.is_outside and (is_outside or fact.more != "temp")
    if fact.kind in ("fetches", "runs_project"):
        return is_outside
    return fact.kind in _STAKES


def _look_at(step: Step, effects: Effects, outside: Sequence[Outside]) -> Effects:
    if sum((step.command is not None, bool(step.do or step.app), bool(step.name))) != 1:
        effects.unclear("no_action")
        return effects
    if step.do or step.app:
        apps.analyze(step, effects, outside)
        return effects
    folder = Path(step.folder or step.project or ".")
    project = Path(step.project or folder)
    command, name, given = step.command, step.name, step.arguments
    if name == "run_command":
        command = str(given["command"])
    elif name in ("git_status", "git_diff"):
        command = name.replace("_", " ") + (f" -- {shlex.quote(given['path'])}" if given.get("path") else "")
    if command is not None:
        if not command.strip():
            effects.unclear("no_action")
            return effects
        return of_command(command, folder, project, step.shell, step.own)
    files = Files(project, effects, step.own)
    if name in _READS or name in _WRITES:
        if name in _WRITES and not given.get("path"):
            effects.unclear("no_action", name)
        path = Arg(str(given.get("path") or "."))
        try:
            if name in _READS:
                files.read(path, Path(os.path.realpath(folder)))
            else:  # The tools of the helper show what they change and refuse a file that they have not read.
                files.write(path, Path(os.path.realpath(folder)), edits=True)
        except Unclear as error:
            effects.unclear(error.reason, error.name)
    elif name not in _QUIET:
        effects.unclear("unknown_program", name)
    return effects


_PIECE = re.compile(r"[\w.@%+~:/-]{6,}")


def _from_outside(step: Step, outside: Sequence[Outside]) -> str:
    """The longest address, file name or long word in the step that was also read from outside. Only for the explanation:
    no decision depends on it, because an order can be written in a thousand ways."""
    if not outside:
        return ""
    said: list[str] = []
    values: list[Any] = [step.command, step.arguments, step.given]
    while values and len(said) < 200:
        value = values.pop()
        if isinstance(value, str):
            said.append(value[:8000])
        elif isinstance(value, (dict, list, tuple)):
            values.extend(list(value.values() if isinstance(value, dict) else value)[:100])
    text = fold(unquote(" ".join(said))[:16000])
    seen = fold(" ".join((o.text if isinstance(o, Outside) else str(o.get("text")))[:20000] for o in outside[-20:]))
    pieces = dict.fromkeys(piece.strip(".:/") for whole in _PIECE.findall(text)[:200] for piece in whole.split("://"))
    found = [piece for piece in pieces if len(piece) > 5 and (len(piece) > 11 or re.search(r"[/:.@]", piece)) and piece in seen]
    return max(found, key=len, default="")
