"""Finds out what the lines about a session's work need to know: what a step does, how a run ended,
what a command would delete, when a limit starts over. The texts themselves are in words.py."""

from __future__ import annotations

import glob
import os
import re
import shlex
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from . import words
from .hyg.words import folder_of, given, lines_changed, plain, short_command, short_path, web_place
from .models import ApprovalRequest, LastRun, PlanStep, SessionSummary, ToolCallItem

LONGEST = 60


def line_of(text: str, longest: int = LONGEST) -> str:
    """One line that fits. What is code still ends as code."""
    line = " ".join(plain(text).split())
    line = line if line.endswith("..") else line.removesuffix(".")
    if len(line) <= longest:
        return line
    if line[: longest - 1].count("`") % 2:
        return line[: longest - 2].rstrip() + "…`"
    cut = line[: longest - 1]
    at = cut.rfind(" ")
    return (cut[:at] if at > longest // 2 else cut).rstrip(" ,;:.") + "…"


def question_of(text: str) -> str:
    """The question itself, without what is explained around it."""
    lines = [line for line in text.splitlines() if line.strip()] or [text]
    return line_of(next((line for line in lines if line.rstrip().endswith("?")), lines[0]))


def folder_name(session: SessionSummary) -> str:
    return folder_of({"copy_of": session.copy_of, "workspace_path": session.workspace_path})


def moment(stamp: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone() if stamp else None
    except ValueError:
        return None


def clock(stamp: str | None, now: datetime | None = None) -> str | None:
    """The time, with the day when that is not today."""
    at = moment(stamp)
    if at is None:
        return None
    days = (at.date() - (now or datetime.now().astimezone()).date()).days
    day = f"{at:%A}" if days < 7 else f"{at:%b} {at.day}"
    return words.at_a_time(f"{at:%I:%M %p}".removeprefix("0"), None if days <= 0 else words.TOMORROW if days == 1 else day)


# What it does


def step_of_plan(steps: list[PlanStep]) -> str | None:
    if len(steps) < 2 or not any(step.status in ("pending", "in_progress") for step in steps):
        return None
    current = next((n for n, step in enumerate(steps) if step.status == "in_progress"), None)
    if current is None:
        current = next(n for n, step in enumerate(steps) if step.status == "pending")
    return words.step_of_plan(current + 1, len(steps))


_IS_TOOL = re.compile(r"[a-z]+(_[a-z]+)+|helper")


def doing(state: str, detail: str | None, step: ToolCallItem | None, plan: str | None) -> str:
    """What it does at this moment."""
    told = (detail or "").strip().removesuffix("...")
    first, _, rest = told.partition(" ")
    if state == "running_tool" and step is not None:
        line = _step(step)
    elif first == "Running" and _IS_TOOL.fullmatch(rest):
        # Before anything else is known about the step.
        line = _step(ToolCallItem(id="", name=rest, arguments_json="{}"))
    else:
        end = "," if first.endswith(",") else ""
        first = first.removesuffix(",")
        line = words.WRITES_ANSWER if told == "Writing" else f"{words.DOES.get(first, first)}{end} {rest}".strip()
    line = line or words.WORKS
    if not plan:
        return line_of(line)
    return words.with_step(line_of(line, LONGEST - len(words.with_step("", plan))), plan)


def _step(tool: ToolCallItem) -> str:
    args = given(tool.arguments_json)

    def value(key: str) -> str | None:
        found = args.get(key)
        return " ".join(plain(found).split()) or None if isinstance(found, str) else None

    file = Path(value("path") or "").name or None
    match tool.name:
        case "run_command":
            return words.runs(short_command(value("command") or "") or None)
        case "write_file":
            return words.writes(file)
        case "edit_file":
            return words.changes(file)
        case "read_file":
            return words.reads(file)
        case "list_dir":
            return words.looks_around(file)
        case "find_files" | "search_files":
            return words.looks_for(value("pattern") or value("query"))
        case "git_status" | "git_diff":
            return words.LOOKS_AT_CHANGES
        case "update_plan" | "update_focus":
            return words.UPDATES_PLAN
        case "web_search":
            return words.searches_web(value("query"))
        case "web_fetch":
            return words.reads_page(web_place(value("url") or "") or None)
        case "helper":
            return words.has_helper(value("task"))
    return words.uses(value("tool") or plain(tool.name).replace("_", " "))


# How it ended


def failure(run: LastRun) -> tuple[str, bool]:
    """What went wrong, and whether the same is to be tried again."""
    detail = " ".join((run.detail or "").split())
    match run.outcome:
        case "turn_limit":
            return words.too_many_turns(detail), False
        case "cut_off":
            return words.CUT_OFF, False
        case "interrupted":
            return words.INTERRUPTED, False
        case "empty":
            return words.WITHOUT_ANSWER, True
    sentence = re.split(r"(?<=[.!?])\s", detail, maxsplit=1)[0]
    return words.failed(sentence) if sentence else words.FAILED, True


class Limit(BaseModel):
    """The plan someone pays for allows no more for now."""

    agent: str
    name: str
    until: str | None = None
    # Goes on by itself at that time.
    goes_on: bool = False
    # It did that once already, and the limit was still used up.
    is_again: bool = False


_IS_LIMIT = re.compile(
    r"\b(usage|session|weekly|daily|opus|sonnet|\d+-hour|message)[ -](\w+ )?limit\b|\b(hit|reached) your (\w+ )?limit\b"
    r"|\blimit reached\b|\bquota\b|RESOURCE_EXHAUSTED",
    re.IGNORECASE,
)
_IS_OTHER = re.compile(r"context|token|too long|length", re.IGNORECASE)
_SPANS = {"d": 86400, "h": 3600, "m": 60, "s": 1}


def limit_of(
    detail: str | None, agent: str, name: str, usage: list[tuple[float, float | None]], now: datetime | None = None
) -> Limit | None:
    """Reads from an error that a limit is used up, and when it starts over. `usage` has the part
    that is used and the time of the new start for each limit the agent told about."""
    text = detail or ""
    now = now or datetime.now().astimezone()
    if not _IS_LIMIT.search(text) or (_IS_OTHER.search(text) and "usage" not in text.lower()):
        return None
    until = _time_in(text, now)
    if until is None:
        ends = [at for used, at in usage if used >= 0.99 and at]
        until = datetime.fromtimestamp(max(ends), UTC) if ends else None
    if until is not None and until <= now:
        until = None
    return Limit(
        agent=agent, name=name, until=until.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if until else None
    )


def _time_in(text: str, now: datetime) -> datetime | None:
    if found := re.search(r"\|(\d{10})\b", text):
        return datetime.fromtimestamp(int(found[1]), UTC)
    if found := re.search(r"\b(?:again|reset|resets) (?:in|after) ((?:\d+ ?[a-z]+,? ?(?:and )?)+)", text, re.IGNORECASE):
        seconds = sum(int(n) * _SPANS[unit.lower()] for n, unit in re.findall(r"(\d+) ?([dhms])", found[1], re.IGNORECASE))
        return now + timedelta(seconds=seconds) if seconds else None
    found = re.search(
        r"\b(?:resets?|again) (?:at |on )?(?:([A-Z][a-z]{2})[a-z]* (\d{1,2})(?:,| at)? )?(\d{1,2})(?::(\d\d))? ?([apAP])\.?[mM]\b"
        r"(?:[^(]{0,5}\(([A-Za-z_]+/[A-Za-z_/]+)\))?",
        text,
    )  # fmt: skip
    if found is None:
        return None
    month, day, hour, minute, half, zone = found.groups()
    try:
        here = now.astimezone(ZoneInfo(zone)) if zone else now
        at = here.replace(hour=int(hour) % 12 + (12 if half in "pP" else 0), minute=int(minute or 0), second=0, microsecond=0)
        if month:
            at = at.replace(month=datetime.strptime(month, "%b").month, day=int(day))
            return at if at > here else at.replace(year=at.year + 1)
    except (ValueError, KeyError, OSError):
        return None
    return at if at > here else at + timedelta(days=1)


# What is at stake

_BETWEEN = {"&&", "||", ";", "|", "&", "\n", ";;", "|&"}
_HARMLESS = {"cat", "date", "echo", "head", "ls", "mkdir", "printf", "pwd", "sleep", "tail", "true", "wc", "which"}
_MOST_COUNTED = 100_000


def stake_of(approval: ApprovalRequest, folder: str) -> str:
    """What a yes would do, as far as that can be known. It looks at the files, so not in the main loop."""
    args = given(approval.arguments_json)
    path = str(args.get("path") or "")
    match approval.tool_name:
        case "run_command":
            command = approval.command or str(args.get("command") or "")
            return line_of(_command_at_stake(command, folder) or words.wants_to_run(short_command(command)))
        case "write_file" | "edit_file":
            is_new = approval.tool_name == "write_file" and not lines_changed(approval.diff_preview)[1]
            # Where it is matters as soon as it is not in the session's own folder.
            place = (Path(path).name if _is_inside(path, folder) else short_path(path)) or None
            return line_of(words.wants_to_write(place) if is_new else words.wants_to_change(place))
        case "web_fetch":
            return line_of(words.wants_to_open(web_place(str(args.get("url") or "")) or None))
        case "web_search":
            return line_of(words.wants_to_search_web(str(args.get("query") or "") or None))
    return line_of(words.wants_to_use(str(args.get("tool") or approval.tool_name.replace("_", " "))))


def _is_inside(path: str, folder: str) -> bool:
    whole = os.path.realpath(os.path.join(folder, path))
    return whole.startswith(os.path.realpath(folder) + "/")


def _command_at_stake(command: str, folder: str) -> str | None:
    """Only for what is simple enough to be sure of it."""
    if re.search(r"[$`<>(){}]", command):
        return None
    lexer = shlex.shlex(command, posix=True, punctuation_chars="&|;\n")
    lexer.whitespace, lexer.whitespace_split, lexer.commenters = " \t\r", True, ""
    parts: list[list[str]] = [[]]
    try:
        for word in lexer:
            if word in _BETWEEN or not word.strip():
                parts.append([])
            else:
                parts[-1].append(word)
    except ValueError:
        return None
    place, deleted, at = Path(folder), [], 0
    # What cannot be taken back, and what else it does.
    stakes: list[str] = []
    others: list[str] = []
    for part in filter(None, parts):
        if part[0] == "cd" and len(part) == 2:
            place = place / os.path.expanduser(part[1])
        elif part[0] == "rm":
            wanted = [word for word in part[1:] if not word.startswith("-")]
            found = [path for word in wanted for path in _matching(word, place)]
            at = at if deleted else len(stakes)
            deleted += found
        elif part[:2] == ["git", "reset"] and "--hard" in part:
            stakes.append(words.THROWS_AWAY)
        elif part[:2] == ["git", "push"]:
            is_forced = any(word in ("-f", "--force", "--force-with-lease") or word.startswith("+") for word in part[2:])
            stakes.append(words.OVERWRITES_SERVER if is_forced else words.PUSHES)
        elif part[0] not in _HARMLESS:
            # Only what comes after the stake is said by name.
            others.append(short_command(shlex.join(part)) if stakes or deleted else "")
    if deleted:
        stakes.insert(at, _deletes(deleted))
    if not stakes:
        return None
    if len(stakes) + len(others) == 1:
        return stakes[0]
    if len(stakes) + len(others) == 2 and (len(stakes) == 2 or others[0]):
        return words.stake_then_stake(*stakes) if len(stakes) == 2 else words.stake_then_runs(stakes[0], others[0])
    return words.stake_and_more(stakes[0])


def _matching(word: str, place: Path) -> list[Path]:
    path = place / os.path.expanduser(word)
    if path.exists() or path.is_symlink():
        return [path]
    return [Path(found) for found in sorted(glob.glob(str(path)))]


def _files_in(places: list[Path]) -> tuple[int, bool]:
    """How many files, and whether there are more. A person waits, so it does not count for long."""
    end, total = time.monotonic() + 0.5, 0
    for path in places:
        if path.is_symlink() or not path.is_dir():
            total += 1
            continue
        for _, _, names in os.walk(path):
            total += len(names)
            if total > _MOST_COUNTED or time.monotonic() > end:
                return total, True
    return total, False


def _deletes(places: list[Path]) -> str:
    names = [path.resolve().name if path.name in (".", "..", "") else path.name for path in places]
    only_files = all(path.is_symlink() or not path.is_dir() for path in places)
    if len(places) == 1 and only_files:
        return words.deletes_file(names[0])
    files, is_more = _files_in(places)
    if len(places) == 1:
        return words.deletes_files(files, names[0], is_more) if files else words.deletes_empty_folder(names[0])
    where = words.in_two_places(names[0], names[1]) if len(places) == 2 else words.in_places(len(places))
    return words.deletes_files(files, None if only_files else where, is_more)
