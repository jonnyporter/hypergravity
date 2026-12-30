"""What happens in a session, in the words the apps use too. No name of a tool gets through."""

from __future__ import annotations

import argparse
import json
import os
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ..plan_limits import uses_24_hour_clock as uses_24_hour_clock
from .. import i18n as _i
from .. import platform

MODES = {
    "ask": _i.Word("hyg.MODES", "answers without changing files"),
    "plan": _i.Word("hyg.MODES.2", "plans without changing files"),
    "agent": _i.Word("hyg.MODES.3", "asks before editing files or running commands"),
    "auto": _i.Word("hyg.MODES.4", "works on its own with automatic review"),  # words: draft
}
# What a person says and types. The protocol has another word for one of them, and an older script too.
MODE_NAMES = {"ask": "ask", "plan": "plan", "agent": "confirm", "auto": "auto", "bypass": "bypass"}


class ModeChoice(argparse.Action):
    """`--mode confirm`, or `--mode agent` as it was once called."""

    def __init__(self, *args: Any, bypass: bool = True, **kwargs: Any) -> None:
        names = [name for name in MODE_NAMES.values() if bypass or name != "bypass"]
        super().__init__(*args, type=lambda word: MODE_NAMES.get(word, word), choices=names, **kwargs)

    def __call__(self, parser: Any, args: argparse.Namespace, value: Any, option: str | None = None) -> None:
        setattr(args, self.dest, next(mode for mode, name in MODE_NAMES.items() if name == value))


BYPASS_TERMINAL = _i.Word("hyg.bypass.terminal", "Bypass requires confirmation in an interactive terminal.")  # words: draft
BYPASS_CONFIRM = _i.Word("hyg.bypass.confirm", "Type yes to turn on Bypass.")  # words: draft
BYPASS_OLD = _i.Word("hyg.bypass.old", "Update Hypergravity on this computer to use Bypass.")  # words: draft
NO_PROJECT_OLD = _i.Word("hyg.noProject.old", "Update Hypergravity on this computer to work without a project. You can still ask questions with hyg ask --no-project.")  # words: draft
HAS_PROJECT = _i.Word("hyg.noProject.has", "This session already belongs to a project.")  # words: draft
BYPASS_ON = _i.Word("hyg.bypass.on", "Bypass: works without asking and can change files outside this folder.")  # words: draft


# They let text be read in another order than it is written.
_TURNS_AROUND = "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"


def plain(text: str, *, strict: bool = False) -> str:
    """Without characters that could move the cursor, recolour the screen or hide something.

    `strict` also shows characters without a width, for text that someone approves."""
    if text.isascii() and text.isprintable():
        return text
    kept = []
    for c in text:
        kind = unicodedata.category(c)
        hides = c in _TURNS_AROUND or (strict and kind in ("Cf", "Zl", "Zp", "Co", "Cn"))
        if (kind == "Cc" and c not in "\n\t") or hides:
            code = f"\\u{ord(c):04x}" if ord(c) <= 0xFFFF else f"\\U{ord(c):08x}"
            kept.append("" if c == "\r" and not strict else code)
        else:
            kept.append(c)
    return "".join(kept)


def one_line(text: str, limit: int = 100, *, strict: bool = False) -> str:
    if strict:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.strip() for line in plain(text, strict=strict).splitlines() if line.strip()]
    line = lines[0] if lines else ""
    if len(line) > limit:
        return line[: limit - 2].rstrip() + " …"
    return line + (" …" if len(lines) > 1 else "")


def span(seconds: float) -> str:
    whole = int(seconds)
    if whole < 60:
        return _i.t("hyg.span", "{whole} s", whole=whole)
    if whole < 3600:
        rest = _i.t("hyg.span.2", " {value} s", value=whole % 60) if whole % 60 else ""
        return _i.t("hyg.span.3", "{value} min{rest}", value=whole // 60, rest=rest)
    rest = _i.t("hyg.span.4", " {value} min", value=whole % 3600 // 60) if whole % 3600 // 60 else ""
    return _i.t("hyg.span.5", "{value} h{rest}", value=_i.number(whole // 3600, ","), rest=rest)


def sentence(text: str) -> str:
    """Keep a question mark or end with one period."""
    if text.endswith("?"):
        return text
    bare = text.rstrip(".")
    return f"{bare}." if bare else text


def count(number: int, one: str, many: str | None = None) -> str:
    return _i.count(number, one, many)


def number_of_gigabytes(value: float) -> str:
    return _i.number(value, ",.0f") if value >= 99.95 else _i.number(value, ".1f", trim=True)


def gigabytes(value: float) -> str:
    return _i.t("hyg.gigabytes", "{number_of_gigabytes} GB", number_of_gigabytes=number_of_gigabytes(value))


def moment(stamp: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat((stamp or "").replace("Z", "+00:00")).astimezone()
    except ValueError:
        return None


def when(stamp: str | None, now: datetime | None = None) -> str:
    at = moment(stamp)
    if at is None:
        return ""
    now = now or datetime.now().astimezone()
    days = (now.date() - at.date()).days
    if days == 0:
        return _i.clock(at, uses_24_hour_clock())
    if days == 1:
        return _i.t("hyg.when", "yesterday")
    return _i.date(at, 1 < days < 7)


def lines_changed(diff: str | None) -> tuple[int, int]:
    added = removed = 0
    in_change = False
    for line in (diff or "").splitlines():
        if line.startswith("@@"):
            in_change = True
        elif line.startswith("diff --git"):
            in_change = False
        elif not in_change and line.startswith(("+++", "---")):
            continue
        elif line.startswith("+"):
            added += 1
        elif line.startswith("-"):
            removed += 1
    return added, removed


# ----------------------------------------------------------------------- steps


@dataclass
class Step:
    words: str
    code: str = ""
    rest: str = ""
    added: int = 0
    removed: int = 0
    is_bad: bool = False

    def __str__(self) -> str:
        return " ".join(part for part in (self.words, self.code) if part) + self.rest


_FAILED = re.compile(r"\b(\d{1,3}(?:,\d{3})+|\d{1,6}) (?:failed|failures?|errors?)\b")
# What was not done, for "Didn’t …".
_TO_DO = {
    "run_command": _i.Word("hyg._TO_DO", "run"), "write_file": _i.Word("hyg._TO_DO.2", "write"), "edit_file": _i.Word("hyg._TO_DO.3", "change"), "read_file": _i.Word("hyg._TO_DO.4", "read"),
    "list_dir": _i.Word("hyg._TO_DO.5", "look in"), "find_files": _i.Word("hyg._TO_DO.6", "look for"), "search_files": _i.Word("hyg._TO_DO.7", "search for"), "git_status": _i.Word("hyg._TO_DO.8", "check"),
    "git_diff": _i.Word("hyg._TO_DO.9", "check"), "update_plan": _i.Word("hyg._TO_DO.10", "update"), "update_focus": _i.Word("hyg._TO_DO.11", "update"), "ask_user": _i.Word("hyg._TO_DO.12", "ask"),
    "web_fetch": _i.Word("hyg._TO_DO.13", "read"), "web_search": _i.Word("hyg._TO_DO.14", "search the web for"), "helper": _i.Word("hyg._TO_DO.15", "use another agent for"),
}
_CUT = {"Interrupted": _i.Word("hyg._CUT", ", stopped"), "Cancelled": _i.Word("hyg._CUT", ", stopped"), "Skipped": _i.Word("hyg._CUT.2", ", skipped"), "Blocked": _i.Word("hyg._CUT.3", ", not allowed")}


def short_command(command: str) -> str:
    """The first line, without the change of folder that models like to put in front."""
    line = one_line(command, 90)
    if match := re.match(r"cd [^;|&`$()<>]*&& (.+)", line):
        return match[1]
    return line


def web_place(address: str) -> str:
    parts = urlparse(address)
    return (parts.netloc + parts.path.rstrip("/")) or address


def given(raw: str) -> dict[str, Any]:
    try:
        found = json.loads(raw or "{}")
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def step_of(tool: dict[str, Any]) -> Step:
    """One step of the work, as it is now: running, over, refused or failed."""
    name, status = tool.get("name", ""), tool.get("status", "running")
    args, output = given(tool.get("arguments_json", "")), tool.get("output") or ""
    is_running = status in ("running", "pending_approval", "waiting_answer")

    def value(key: str) -> str:
        found = args.get(key)
        return plain(found) if isinstance(found, str) else ""

    file = Path(value("path")).name
    added = removed = 0
    if name == "run_command":
        words, code = (_i.t("hyg.step_of", "Running") if is_running else _i.t("hyg.step_of.2", "Ran")), short_command(value("command"))
        code = code or _i.t("hyg.step_of.3", "a command")
    elif name in ("write_file", "edit_file"):
        added, removed = lines_changed(tool.get("diff_preview"))
        is_new = name == "write_file" and not removed
        words = (_i.t("hyg.step_of.4", "Writing") if is_running else _i.t("hyg.step_of.5", "Wrote")) if is_new else (_i.t("hyg.step_of.6", "Changing") if is_running else _i.t("hyg.step_of.7", "Changed"))
        code = file or _i.t("hyg.step_of.8", "a file")
    elif name == "read_file":
        words, code = (_i.t("hyg.step_of.9", "Reading") if is_running else _i.t("hyg.step_of.10", "Read")), file or _i.t("hyg.step_of.11", "a file")
    elif name == "list_dir":
        words, code = (_i.t("hyg.step_of.12", "Looking in") if is_running else _i.t("hyg.step_of.13", "Looked in")), file or _i.t("hyg.step_of.14", "the folder")
    elif name == "find_files":
        words, code = (_i.t("hyg.step_of.15", "Looking for") if is_running else _i.t("hyg.step_of.16", "Looked for")), value("pattern") or _i.t("hyg.step_of.17", "files")
    elif name == "search_files":
        words, code = (_i.t("hyg.step_of.18", "Searching for") if is_running else _i.t("hyg.step_of.19", "Searched for")), value("query") or _i.t("hyg.step_of.20", "text")
    elif name in ("git_status", "git_diff"):
        words, code = (_i.t("hyg.step_of.21", "Checking") if is_running else _i.t("hyg.step_of.22", "Checked")), _i.t("hyg.step_of.23", "changes")
    elif name in ("update_plan", "update_focus"):
        words, code = (_i.t("hyg.step_of.24", "Updating") if is_running else _i.t("hyg.step_of.25", "Updated")), _i.t("hyg.step_of.26", "plan")
    elif name == "ask_user":
        words, code = (_i.t("hyg.step_of.27", "Asking") if is_running else _i.t("hyg.step_of.28", "Asked")), _i.t("hyg.step_of.29", "you a question")
    elif name == "web_search":
        words = _i.t("hyg.step_of.30", "Searching the web for") if is_running else _i.t("hyg.step_of.31", "Searched the web for")
        code = value("query") or _i.t("hyg.step_of.32", "something")
    elif name == "web_fetch":
        words, code = (_i.t("hyg.step_of.33", "Reading") if is_running else _i.t("hyg.step_of.34", "Read")), web_place(value("url")) or _i.t("hyg.step_of.35", "a web page")
    elif name == "helper":
        words = _i.t("hyg.step_of.36", "Using another agent for") if is_running else _i.t("hyg.step_of.37", "Used another agent for")
        code = one_line(value("task"), 80) or _i.t("hyg.step_of.38", "a task")
    else:
        words = _i.t("hyg.step_of.39", "Using") if is_running else _i.t("hyg.step_of.40", "Used")
        code = value("tool") or plain(name).replace("_", " ")

    step = Step(words, code, added=added, removed=removed)
    if status == "error" and tool.get("stop_reason") != "Blocked":
        step.is_bad, step.rest, step.added, step.removed = True, _i.t("hyg.step_of.41", ", failed"), 0, 0
        timed_out = tool.get("timed_out")
        if timed_out is True or (timed_out is None and output.startswith("Command timed out")):
            step.rest = _i.t("hyg.step_of.42", ", timed out")
        elif name == "run_command":
            failed = next((n for m in _FAILED.finditer(output) if (n := int(m[1].replace(",", "")))), 0)
            step.rest = _i.t("hyg.step_of.43", ", {failed} failed", failed=_i.number(failed, ",")) if failed else _i.t("hyg.step_of.44", ", failed")
    elif status in ("rejected", "error"):
        step.is_bad = status == "error"
        cut = tool.get("stop_reason")
        if cut is None and tool.get("timed_out") is None:
            # Older transcripts only have the output.
            cut = next((start for start in __getattr__("_CUT") if output.startswith(start)), None)
        if cut not in __getattr__("_CUT"):
            step.words, step.rest = _i.t("hyg.step_of.45", "Denied"), ""  # words: draft
            if name == "run_command" and short_command(value("command")):
                step.code = _i.t("hyg.step_of.46", "`{code}`", code=code)
        else:
            action = _i.t("hyg.step_of.47", "edit_file") if name == "write_file" and not is_new else name
            done = _i.t("hyg.step_of.48", "finish") if name == "run_command" and cut in ("Interrupted", "Cancelled") else __getattr__("_TO_DO").get(action, _i.t("hyg.step_of.49", "use"))
            step.words, step.rest = _i.t("hyg.step_of.50", "Didn’t {done}", done=done), __getattr__("_CUT")[cut]
        step.added = step.removed = 0
    return step


# -------------------------------------------------------------------- approvals


@dataclass
class Wish:
    """What it wants to do, for someone who has to say yes or no."""

    question: str
    command: str = ""
    diff: str = ""
    more: str = ""
    warning: str = ""
    is_file: bool = False


def wish_of(approval: dict[str, Any]) -> Wish:
    name, args = approval.get("tool_name", ""), given(approval.get("arguments_json", ""))
    if name == "git_hook":
        hook = plain(str(approval.get("hook_name") or _i.t("hyg.wish_of", "Git hook")), strict=True)  # words: draft
        summary = plain(str(approval.get("hook_summary") or approval.get("summary") or ""), strict=True)
        return Wish(_i.t("hyg.wish_of.2", "Run {hook}?", hook=hook), command=summary)  # words: draft
    path = plain(str(args.get("path") or ""), strict=True)
    if name == "run_command":
        command = approval.get("command") or str(args.get("command") or "")
        warning = _i.t("hyg.wish_of.3", "This command can write anywhere on your computer.") if approval.get("sandboxed") is False else ""
        return Wish(_i.t("hyg.wish_of.4", "Run this command?"), command=plain(command.strip(), strict=True), warning=warning)
    if name in ("write_file", "edit_file"):
        diff = approval.get("diff_preview") or ""
        is_new = name == "write_file" and not lines_changed(diff)[1]
        wish = Wish(_i.t("hyg.wish_of.8", "{value} {value2}?", value=_i.t("hyg.wish_of.5", 'Create') if is_new else _i.t("hyg.wish_of.6", 'Edit'), value2=path or _i.t("hyg.wish_of.7", 'a file')), diff=diff, is_file=True)
    elif name == "web_fetch":
        return Wish(_i.t("hyg.wish_of.9", "Read this web page?"), command=plain(str(args.get("url") or ""), strict=True))
    elif name == "web_search":
        return Wish(_i.t("hyg.wish_of.10", "Search the web?"), command=plain(str(args.get("query") or ""), strict=True))
    else:
        wish = Wish(_i.t("hyg.wish_of.11", "Use {plain}?", plain=plain(str(args.get('tool') or name), strict=True)))
    if not wish.diff:
        wish.more = plain(json.dumps(args, indent=2, ensure_ascii=False), strict=True)
    return wish


# --------------------------------------------------------------------- sessions


def folder_of(session: dict[str, Any]) -> str:
    """The folder someone knows it by. For a copy that is the one it was made from."""
    name = Path(session.get("copy_of") or session.get("workspace_path") or "").name
    return plain(name, strict=True) or "/"


def short_path(path: str) -> str:
    home, path = str(Path.home()), plain(path, strict=True)
    if platform.IS_WINDOWS:
        inside = os.path.normcase(path).startswith(os.path.normcase(home) + "\\")
        return "~" + path[len(home) :].replace("\\", "/") if inside or os.path.normcase(path) == os.path.normcase(home) else path
    return "~" + path[len(home) :] if path == home or path.startswith(home + "/") else path


def ending_of(session: dict[str, Any]) -> tuple[str, bool]:
    """How the last work ended, and whether that is a good end."""
    run = session.get("last_run") or {}
    # Agents can finish without sending a final plan update.
    if run.get("outcome") == "completed":
        return _i.t("hyg.ending_of", "Done"), True
    steps = session.get("plan_steps") or []
    still_open = sum(s.get("status") in ("pending", "in_progress") for s in steps)
    left = _i.t("hyg.ending_of.2", ", {still_open} of {count} left", still_open=_i.number(still_open, ","), count=count(len(steps), 'step')) if still_open else ""
    outcome = run.get("outcome")
    if outcome == "error":
        detail = one_line(run.get("detail") or "", 400).rstrip(".")
        return _i.t("hyg.ending_of.3", "Stopped with an error{value}", value=': ' + detail if detail else ''), False
    if outcome == "cut_off":
        return _i.t("hyg.ending_of.4", "Answer cut off, too long"), False
    if outcome == "turn_limit":
        raw = str(run.get("detail") or "")
        steps = count(int(raw), "step") if raw.isdecimal() else ""
        if steps:
            return _i.t("hyg.ending_of.6", "The agent stopped at its own limit of {turns}{left}", turns=steps, left=left), False  # words: draft
        return _i.t("hyg.ending_of.5", "The agent stopped at its own step limit{left}", left=left), False  # words: draft
    if outcome == "interrupted":
        return _i.t("hyg.ending_of.7", "Cut off when Hypergravity closed on your computer{left}", left=left), False
    if outcome == "stopped":
        return _i.t("hyg.ending_of.8", "Stopped by you{left}", left=left), False
    if outcome == "empty":
        return _i.t("hyg.ending_of.9", "Stopped without an answer{left}", left=left), False
    return (_i.t("hyg.ending_of.10", "Stopped{left}", left=left), False) if left else (_i.t("hyg.ending_of", "Done"), True)


def took(session: dict[str, Any]) -> str:
    run = session.get("last_run") or {}
    start, end = moment(run.get("started_at")), moment(run.get("ended_at"))
    return span((end - start).total_seconds()) if start and end and end > start else ""


# ----------------------------------------------------------------------- files

# The part of `hyg help` about editing files and managing `.env`. 80 characters in a line at most.
# words: draft
HELP_WITH_FILES = _i.Word("hyg.HELP_WITH_FILES", """\
Files
  hyg edit FILE        open a file in Hypergravity
  hyg env              list .env keys and what’s missing
  hyg env set NAME     set a value without showing it, or pipe it in
  hyg env rm NAME      remove a key from .env
  hyg doc info FILE    show document format and size
  hyg doc read FILE [--page N | --rows A:B]  read a page or rows""")

# `hyg doc` usage and validation messages.
# words: draft
DOC_USAGE = _i.Word("hyg.DOC_USAGE", "Use hyg doc info FILE or hyg doc read FILE [--page N | --rows A:B].")

# words: draft
DOC_EMPTY_PATH = _i.Word("hyg.DOC_EMPTY_PATH", "Name a file: hyg doc info FILE or hyg doc read FILE.")

# words: draft
DOC_PAGE_INVALID = _i.Word("hyg.DOC_PAGE_INVALID", "Use a positive page number, such as --page 1.")

# words: draft
DOC_ROWS_INVALID = _i.Word("hyg.DOC_ROWS_INVALID", "Use a 1-based row range, such as --rows 1:50.")

# words: draft
DOC_PAGE_AND_ROWS = _i.Word("hyg.DOC_PAGE_AND_ROWS", "Use either --page or --rows, not both.")

# words: draft
DOC_PAGE_ON_INFO = _i.Word("hyg.DOC_PAGE_ON_INFO", "--page and --rows can only be used with hyg doc read.")

# words: draft
DOC_PAGE_ONLY_DOCUMENT = _i.Word("hyg.DOC_PAGE_ONLY_DOCUMENT", "Use --rows A:B for tables instead of --page.")

# words: draft
DOC_ROWS_ONLY_TABLE = _i.Word("hyg.DOC_ROWS_ONLY_TABLE", "Use --page N for documents instead of --rows.")

# words: draft
UPDATE_FOR_DOCS = _i.Word("hyg.UPDATE_FOR_DOCS", "Update Hypergravity on your computer to see previews.")

# words: draft
DOC_SHEET_EMPTY = _i.Word("hyg.DOC_SHEET_EMPTY", "This sheet is empty")

# words: draft
DOC_SECRET_REFUSED = _i.Word("hyg.DOC_SECRET_REFUSED", "Secret and .env files can’t be read with hyg doc. Use hyg env instead.")


# Shown when `hyg doc read` receives a row range past the end of a table.
# words: draft
def doc_no_rows_from(row_start: int) -> str:
    return _i.t("hyg.doc_no_rows_from", "No rows starting at {row_start}", row_start=_i.number(row_start, ","))


# Shown on stderr when `hyg doc read --rows` exceeds the per-page limit in --json mode.
# words: draft
def doc_rows_capped(limit: int) -> str:
    return _i.t("hyg.doc_rows_capped", "Showing up to {limit} rows per call.", limit=_i.number(limit, ","))

# Someone passed a value on the command line to `hyg env set` or `hyg env NAME=VALUE`.
# words: draft
ENV_VALUE_ON_COMMAND_LINE = (
    _i.Word("hyg.ENV_VALUE_ON_COMMAND_LINE", "Don’t pass values on the command line, because your shell history keeps them. "
    "Run hyg env set NAME instead, or pipe the value in.")
)

# `hyg env` was called with unknown arguments.
# words: draft
ENV_USAGE = _i.Word("hyg.ENV_USAGE", "Use hyg env, hyg env set NAME, or hyg env rm NAME.")

# `hyg env set` was called without a name.
# words: draft
ENV_SET_USAGE = _i.Word("hyg.ENV_SET_USAGE", "Name the key to set: hyg env set NAME.")

# `hyg env rm` was called without a name, or with too many arguments.
# words: draft
ENV_RM_USAGE = _i.Word("hyg.ENV_RM_USAGE", "Name one key to remove: hyg env rm NAME.")

# `hyg env` was called with `-C` or `--folder` without a folder path after it.
# words: draft
ENV_FOLDER_USAGE = _i.Word("hyg.ENV_FOLDER_USAGE", "Name a folder after -C or --folder.")

# Status line while `hyg env` waits for the project code scan to finish.
# words: draft
ENV_LOOKING = _i.Word("hyg.ENV_LOOKING", "Scanning project for .env keys")

# `hyg env` when a project has no `.env` files and no missing names.
# words: draft
ENV_NONE = _i.Word("hyg.ENV_NONE", "No .env files or missing keys in this project")

# Shown under a `.env` file that has no names yet.
# words: draft
ENV_FILE_EMPTY = _i.Word("hyg.ENV_FILE_EMPTY", "No keys")

# Shown in place of a hidden value in `hyg env`.
# words: draft
ENV_HIDDEN = "••••••••"

# Shown for a name whose value is empty in `hyg env`.
# words: draft
ENV_EMPTY = _i.Word("hyg.ENV_EMPTY", "empty")

# Shown beside a `.env` file that is tracked by Git.
# words: draft
ENV_IN_GIT = _i.Word("hyg.ENV_IN_GIT", "tracked by Git")

# Shown beside a `.env` file that cannot be changed.
# words: draft
ENV_READ_ONLY = _i.Word("hyg.ENV_READ_ONLY", "read-only")

# Shown beside a name that changes how programs start, such as PATH or NODE_OPTIONS.
# words: draft
ENV_RISKY = _i.Word("hyg.ENV_RISKY", "changes how programs start")

# Shown beside a secret whose name exposes it to browsers, such as VITE_SECRET.
# words: draft
ENV_PUBLIC = _i.Word("hyg.ENV_PUBLIC", "exposed to browsers")

# Shown beside a name that appears more than once in the same `.env` file.
# words: draft
ENV_TWICE = _i.Word("hyg.ENV_TWICE", "set more than once")

# Shown beside a value that contains invisible characters.
# words: draft
ENV_UNSEEN = _i.Word("hyg.ENV_UNSEEN", "contains invisible characters")


# Shown beside a name whose value differs in the project or in copies.
# words: draft
def env_differs(where: list[str]) -> str:
    if where == ["project"]:
        return _i.t("hyg.env_differs", "differs in the project")
    return _i.t("hyg.env_differs.2", "differs in {count}", count=count(len(where), 'copy', 'copies'))


# Shown under a `.env` file that has lines that could not be parsed.
# words: draft
def env_odd_lines(lines: list[int]) -> str:
    if len(lines) == 1:
        return _i.t("hyg.env_odd_lines", "Unreadable line: {value}", value=lines[0])
    shown = _i.listed(map(str, lines[:5]))
    return _i.t("hyg.env_odd_lines.2", "Unreadable lines: {shown}{value}", shown=shown, value=' …' if len(lines) > 5 else '')


# Heading above missing names in `hyg env`.
# words: draft
ENV_MISSING = _i.Word("hyg.ENV_MISSING", "Missing")


# Shown beside a missing name that the code reads without a default.
# words: draft
def env_missing_in_code(path: str, line: int) -> str:
    return _i.t("hyg.env_missing_in_code", "read by {path}:{line}", path=path, line=line) if line else _i.t("hyg.env_missing_in_code.2", "read by {path}", path=path)


# Shown beside a missing name that comes from an example file.
# words: draft
def env_missing_in_example(path: str) -> str:
    return _i.t("hyg.env_missing_in_example", "in {path}", path=path)


# Shown beside a missing name that exists in the project when viewing a copy.
# words: draft
ENV_MISSING_IN_PROJECT = _i.Word("hyg.ENV_MISSING_IN_PROJECT", "in the project")

# Shown beside a missing name that exists in another session's copy.
# words: draft
ENV_MISSING_IN_COPY = _i.Word("hyg.ENV_MISSING_IN_COPY", "in another copy")


# Shown beside a missing name when its target file is not `.env`.
# words: draft
def env_for_file(path: str) -> str:
    return _i.t("hyg.env_for_file", "for {path}", path=path)


# Prompt shown by `hyg env set NAME` before reading a value without echoing it.
# words: draft
def env_prompt(name: str) -> str:
    return _i.t("hyg.env_prompt", "Value for {name} (hidden): ", name=name)


# `hyg env set NAME` when standard input is neither a terminal nor a pipe or file.
# words: draft
ENV_NEEDS_TERMINAL = _i.Word("hyg.ENV_NEEDS_TERMINAL", "Run hyg env set NAME in a terminal, or pipe the value in.")

# `hyg env set NAME` when no value was typed or piped in.
# words: draft
ENV_NOTHING_ENTERED = _i.Word("hyg.ENV_NOTHING_ENTERED", "No value entered. Nothing was changed.")

# `hyg env set NAME` when the value exceeds 64 KB.
# words: draft
ENV_VALUE_TOO_LARGE = _i.Word("hyg.ENV_VALUE_TOO_LARGE", "Value is too large. Nothing was changed.")

# `hyg env set NAME` when the input is not valid UTF-8 text.
# words: draft
ENV_VALUE_NOT_TEXT = _i.Word("hyg.ENV_VALUE_NOT_TEXT", "Value isn’t valid text. Nothing was changed.")


# Shown after `hyg env set NAME` writes a value.
# words: draft
def env_saved(name: str, path: str, also_in: int) -> str:
    if also_in:
        return _i.t("hyg.env_saved", "Saved {name} in {path}, and in {count}.", name=name, path=path, count=count(also_in, 'copy', 'copies'))
    return _i.t("hyg.env_saved.2", "Saved {name} in {path}.", name=name, path=path)


# Shown after `hyg env rm NAME` removes a name.
# words: draft
def env_removed(name: str, path: str, also_in: int) -> str:
    if also_in:
        return _i.t("hyg.env_removed", "Removed {name} from {path}, and from {count}.", name=name, path=path, count=count(also_in, 'copy', 'copies'))
    return _i.t("hyg.env_removed.2", "Removed {name} from {path}.", name=name, path=path)


# Shown when `hyg env rm NAME` cannot find the name in any `.env` file of the project.
# words: draft
def env_not_found(name: str) -> str:
    return _i.t("hyg.env_not_found", "{name} isn’t set in this project. Nothing was changed.", name=name)


# Shown when `hyg edit FILE` cannot find the file.
# words: draft
def edit_not_found(path: str) -> str:
    return _i.t("hyg.edit_not_found", "File not found: {path}{value}", path=path, value='' if path.endswith('.') else '.')  # words: draft


# Shown when `hyg edit FILE` is given a folder instead of a file.
# words: draft
def edit_is_folder(path: str) -> str:
    return _i.t("hyg.edit_is_folder", "{path} is a folder. Open it with `hyg open {path}`.", path=path)  # words: draft


# Shown when `hyg edit FILE` is given something that is neither a file nor a folder.
# words: draft
def edit_not_file(path: str) -> str:
    return _i.t("hyg.edit_not_file", "{path} can’t be opened as a file.", path=path)


# Shown when `hyg edit -C FOLDER` names a folder that does not exist.
# words: draft
def edit_folder_not_found(path: str) -> str:
    return _i.t("hyg.edit_folder_not_found", "Folder not found: {path}{value}", path=path, value='' if path.endswith('.') else '.')  # words: draft


# Shown when `hyg edit` is given an empty file path.
# words: draft
EDIT_EMPTY_PATH = _i.Word("hyg.EDIT_EMPTY_PATH", "Name a file to open: hyg edit FILE.")


# ------------------------------------------------------------------ first start

# `choose_worker` when neither a ready agent nor an eligible local model is available.
# words: draft
FIRST_START_NO_WORKER = (
    _i.Word("hyg.FIRST_START_NO_WORKER", "No agent or model is ready on this computer. Run hyg agents to sign in, or hyg get to download a model.")
)


# --------------------------------------------------------------------- project

# Continuation lines under `hyg project` in `hyg help`. 80 characters in a line at most.
# words: draft
HELP_WITH_PROJECT = _i.Word("hyg.HELP_WITH_PROJECT", """\
                       --open [FOLDER], init, checkpoints, save [LABEL]
                       make [SESSION] turns work without a project into one
                       save --keep-ignored PATH or --no-ignored
                       --pin, --unpin, --archive or --unarchive
                       restore ID [--file PATH] [--undo]
                       --allowed lists commands, --revoke COMMAND asks again""")  # words: draft

# Usage errors for `hyg project` subcommands and flags.
# words: draft
PROJECT_OPEN_USAGE = _i.Word("hyg.PROJECT_OPEN_USAGE", "Use hyg project --open [FOLDER] or hyg project --open -C FOLDER.")

# words: draft
PROJECT_INIT_USAGE = _i.Word("hyg.PROJECT_INIT_USAGE", "Use hyg project init [FOLDER] or hyg project init -C FOLDER.")

# words: draft
PROJECT_CHECKPOINTS_USAGE = _i.Word("hyg.PROJECT_CHECKPOINTS_USAGE", "Use hyg project checkpoints [FOLDER] or hyg project checkpoints -C FOLDER.")

# words: draft
PROJECT_RESTORE_USAGE = _i.Word("hyg.PROJECT_RESTORE_USAGE", "Use hyg project restore ID [--file PATH] [--undo] [-C FOLDER].")

# words: draft
PROJECT_FILE_ONLY_RESTORE = _i.Word("hyg.PROJECT_FILE_ONLY_RESTORE", "--file can only be used with hyg project restore.")

# words: draft
PROJECT_UNDO_ONLY_RESTORE = _i.Word("hyg.PROJECT_UNDO_ONLY_RESTORE", "--undo can only be used with hyg project restore.")

# words: draft
PROJECT_ALL_USAGE = _i.Word("hyg.PROJECT_ALL_USAGE", "--all can only be used with hyg project or hyg project checkpoints.")

# words: draft
PROJECT_OPEN_NO_JSON = _i.Word("hyg.PROJECT_OPEN_NO_JSON", "--json can’t be used with hyg project --open.")

# words: draft
PROJECT_LABEL_TOO_LONG = _i.Word("hyg.PROJECT_LABEL_TOO_LONG", "Checkpoint name is too long (120 characters max).")

# words: draft
PROJECT_BAD_FILE_PATH = _i.Word("hyg.PROJECT_BAD_FILE_PATH", "File paths for restore must be relative to the project.")

# words: draft
PROJECT_BAD_FOLDER_PATH = _i.Word("hyg.PROJECT_BAD_FOLDER_PATH", "This folder path can’t be opened in Hypergravity.")


# Shown after `hyg project init` creates an empty Git repository.
# words: draft
def project_git_started(name: str) -> str:
    return _i.t("hyg.project_git_started", "Started Git in {name}. No files were changed or committed.", name=name)


# Shown by `hyg project checkpoints` when none exist yet.
# words: draft
PROJECT_NO_CHECKPOINTS = _i.Word("hyg.PROJECT_NO_CHECKPOINTS", "No checkpoints saved yet. Save one with: hyg project save.")

# Shown beside a checkpoint saved automatically or before a restore.
# words: draft
PROJECT_CHECKPOINT_KINDS = {
    "by_itself": _i.Word("hyg.PROJECT_CHECKPOINT_KINDS", "automatic"),
    "before": _i.Word("hyg.PROJECT_CHECKPOINT_KINDS.2", "before restore"),
}


# Shown after `hyg project save` saves a checkpoint.
# words: draft
def project_checkpoint_saved(title: str) -> str:
    return _i.t("hyg.project_checkpoint_saved", "Saved checkpoint: {title}", title=title)


# Shown by `hyg project restore` when restoring changes nothing.
# words: draft
PROJECT_CHECKPOINT_NO_CHANGES = _i.Word("hyg.PROJECT_CHECKPOINT_NO_CHANGES", "Files already match this checkpoint.")

# Shown in `hyg project restore` preview when commits moved since the checkpoint.
# words: draft
PROJECT_BRANCH_MOVED = _i.Word("hyg.PROJECT_BRANCH_MOVED", "Commits stay unchanged. Only the selected files change.")

# Shown beside each file in `hyg project restore` preview.
# words: draft
PROJECT_RESTORE_FATES = {
    "changed": _i.Word("hyg.PROJECT_RESTORE_FATES", "changed"),
    "created": _i.Word("hyg.PROJECT_RESTORE_FATES.2", "restored"),
    "removed": _i.Word("hyg.PROJECT_RESTORE_FATES.3", "moved aside"),
}

# Shown when workspace files change while waiting for restore confirmation.
# words: draft
PROJECT_PREVIEW_CHANGED = _i.Word("hyg.PROJECT_PREVIEW_CHANGED", "Files changed while waiting. Review the updated preview.")

# Confirmation question before `hyg project restore` touches files.
# words: draft
PROJECT_RESTORE_CONFIRM = _i.Word("hyg.PROJECT_RESTORE_CONFIRM", "Restore these files? Commits stay unchanged.")

# Shown after `hyg project restore` completes.
# words: draft
PROJECT_RESTORED = _i.Word("hyg.PROJECT_RESTORED", "Files restored. A safety checkpoint was saved first.")


# Shown after `hyg project restore` moved new files into quarantine.
# words: draft
def project_moved_aside(number: int, folder: str) -> str:
    what = count(number, "new file")
    return _i.t("hyg.project_moved_aside", "Moved {what} to {folder}.", what=what, folder=folder) if folder else _i.t("hyg.project_moved_aside.2", "Moved {what} aside.", what=what)


# Shown after `hyg project restore` with the exact scoped undo command.
# words: draft
def project_undo_restore(command: str) -> str:
    return _i.t("hyg.project_undo_restore", "Undo with: {command}", command=command)


# ----------------------------------------------------------------- session list

# Extra flags shown beneath `hyg ls` in `hyg help`.
# words: draft
HELP_LIST_EXTRA = _i.Word("hyg.HELP_LIST_EXTRA", "--project, --search WORDS, --later, --archived")

# Group headings and row tags in `hyg ls`.
PINNED = _i.Word("hyg.PINNED", "Pinned")  # words: draft
LATER = _i.Word("hyg.LATER", "Later")  # words: draft
ARCHIVED = _i.Word("hyg.ARCHIVED", "Archived")  # words: draft
UNTIL_NEEDS_YOU = _i.Word("hyg.UNTIL_NEEDS_YOU", "Until it needs you")  # words: draft


# Wake time label for a session put aside with `hyg later`.
def until_time(time: str) -> str:
    return _i.t("hyg.until_time", "Until {time}", time=time)  # words: draft


# Footer hints in `hyg ls` when hidden sessions exist.
def later_hint(number: int) -> str:
    return _i.t("hyg.later_hint", "Later, {number}: hyg ls --later", number=_i.number(number, ","))  # words: draft


def archived_hint(number: int) -> str:
    return _i.t("hyg.archived_hint", "Archived, {number}: hyg ls --archived", number=_i.number(number, ","))  # words: draft


# Empty-state messages for filtered `hyg ls` views.
NO_ACTIVE_SESSIONS = _i.Word("hyg.NO_ACTIVE_SESSIONS", "No current sessions")  # words: draft
NO_LATER_SESSIONS = _i.Word("hyg.NO_LATER_SESSIONS", "No sessions set aside")  # words: draft
NO_ARCHIVED_SESSIONS = _i.Word("hyg.NO_ARCHIVED_SESSIONS", "No archived sessions")  # words: draft
NO_HIDDEN_SESSIONS = _i.Word("hyg.NO_HIDDEN_SESSIONS", "No sessions set aside or archived")  # words: draft
SEARCH_NO_MATCH = _i.Word("hyg.SEARCH_NO_MATCH", "No matching sessions.")  # words: draft
SEARCH_INDEXING = _i.Word("hyg.SEARCH_INDEXING", "Indexing older messages. More results appear shortly.")  # words: draft

# Shown when conflicting flags are passed to `hyg later`.
LATER_FLAG_CONFLICT = _i.Word("hyg.LATER_FLAG_CONFLICT", "Use either --until or --off, not both.")  # words: draft


# Warnings printed to stderr when `/api/sessions/search` reaches its row cap.
def search_capped(limit: int) -> str:
    return _i.t("hyg.search_capped", "Showing the first {limit} matches. Narrow your search to see more.", limit=_i.number(limit, ","))  # words: draft


def search_filtered_capped(limit: int) -> str:
    return _i.t("hyg.search_filtered_capped", "Search stopped at the first {limit} matches before filtering. Narrow your search.", limit=_i.number(limit, ","))  # words: draft


# ------------------------------------------------------------------- decisions

# Line for `hyg decisions` under Sessions in `hyg help`. 72 characters at most.
# words: draft
HELP_DECISIONS = _i.Word("hyg.HELP_DECISIONS", "hyg decisions          review waiting decisions, --json for scripts")

# Empty queue message in `hyg decisions`.
DECISIONS_EMPTY = _i.Word("hyg.DECISIONS_EMPTY", "Nothing waiting for you")  # words: draft

# Label above the command, change excerpt, or question text in `hyg decisions`.
DECISIONS_PROOF = _i.Word("hyg.DECISIONS_PROOF", "Details")  # words: draft

# Shown beside any item that cannot be approved directly in the terminal.
DECISION_OPEN_IN_APP = _i.Word("hyg.DECISION_OPEN_IN_APP", "Open in app")  # words: draft

# Fallback reason when a deferred item carries no `must_read_reason`.
DECISION_MUST_REVIEW = _i.Word("hyg.DECISION_MUST_REVIEW", "Open in app to review before allowing.")  # words: draft

# Fallback reason for an interrupted `external_once` rule step.
DECISION_RULE_UNCERTAIN = _i.Word("hyg.DECISION_RULE_UNCERTAIN", "Check whether this finished before running it again.")  # words: draft

# Shown when deciding a held rule step returns 404 on an older Mac app.
DECISION_RULE_UPDATE_MAC = _i.Word("hyg.DECISION_RULE_UPDATE_MAC", "Update Hypergravity on your computer to decide rule steps.")  # words: draft

# Shown on stderr when `hyg decisions` runs without a terminal and without `--json`.
DECISIONS_NEEDS_TERMINAL = _i.Word("hyg.DECISIONS_NEEDS_TERMINAL", "Run hyg decisions in a terminal to respond, or pass --json.")  # words: draft

# Shown when a question answer is empty or not a listed choice.
DECISION_QUESTION_INVALID = _i.Word("hyg.DECISION_QUESTION_INVALID", "Enter a valid choice and press Return.")  # words: draft


# Count and rough time summary printed above the queue in `hyg decisions`.
def decisions_summary(total: int, estimated_seconds: int) -> str:
    label = count(total, "decision")
    if estimated_seconds < 45:
        return _i.t("hyg.decisions_summary", "{label}, under a minute", label=label)  # words: draft
    if estimated_seconds < 90:
        return _i.t("hyg.decisions_summary.2", "{label}, about a minute", label=label)  # words: draft
    return _i.t("hyg.decisions_summary.3", "{label}, about {round} minutes", label=label, round=_i.number(round(estimated_seconds / 60), ","))  # words: draft


# Footer printed when one or more decisions were left waiting.
def decisions_remaining(number: int) -> str:
    return _i.t("hyg.decisions_remaining", "{count} still waiting", count=count(number, 'decision'))  # words: draft


# Input prompt hint for a question item in `hyg decisions`.
def decision_question_hint(option_count: int, *, allow_custom: bool, can_later: bool) -> str:
    parts: list[str] = []
    if option_count == 1:
        parts.append("1")
    elif option_count > 1:
        parts.append(_i.t("hyg.decision_question_hint", "1 to {option_count}", option_count=option_count))
    if allow_custom:
        parts.append(_i.t("hyg.decision_question_hint.2", "your answer"))
    if can_later:
        parts.append(_i.t("hyg.decision_question_hint.3", "l later"))
    parts.append(_i.t("hyg.decision_question_hint.4", "s set aside"))
    parts.append(_i.t("hyg.decision_question_hint.5", "or q quit"))
    lead = _i.t("hyg.decision_question_hint.6", "Enter ") if (option_count or not allow_custom) else _i.t("hyg.decision_question_hint.7", "Type ")
    return _i.t("hyg.decision_question_hint.8", "{lead}{value}.", lead=lead, value=_i.listed(parts))  # words: draft


# Confirmations printed after each action in `hyg decisions`.
def decision_allowed(title: str) -> str:
    return _i.t("hyg.decision_allowed", "Allowed “{title}”.", title=title)  # words: draft


def decision_denied(title: str) -> str:
    return _i.t("hyg.decision_denied", "Denied “{title}”.", title=title)  # words: draft


def decision_canceled(title: str) -> str:
    return _i.t("hyg.decision_canceled", "Canceled “{title}”.", title=title)  # words: draft


def decision_answered(title: str) -> str:
    return _i.t("hyg.decision_answered", "Answered “{title}”.", title=title)  # words: draft


def decision_action_sent(action: str, title: str) -> str:
    return _i.t("hyg.decision_action_sent", "{action} sent for “{title}”.", action=action, title=title)  # words: draft


def decision_put_aside(title: str) -> str:
    return _i.t("hyg.decision_put_aside", "Set aside “{title}” for now.", title=title)  # words: draft


def decision_later(title: str, until_text: str) -> str:
    return _i.t("hyg.decision_later", "Set aside “{title}” {value}{value2}.", title=title, value=until_text[0].lower(), value2=until_text[1:])  # words: draft


# ----------------------------------------------------------- agreed and review

# Continuation lines in `hyg help` for `hyg agreed` and `hyg review`. 80 characters in a line at most.
# words: draft
HELP_EXT = _i.Word("hyg.HELP_EXT", """\
  hyg agreed           show or edit goal, decisions, and boundaries
                       --goal TEXT, --clear-failed ID, --revision N
                       --decision TEXT, --boundary TEXT (replace whole list)
  hyg review           show test issues, read-first places, and notes
                       --run starts a second-agent review
  hyg asked            is everything there that you asked for, --run checks it
                       --finish sends what is missing, --fine N sets one aside""")

# Labels and messages for `hyg agreed`.
AGREED_GOAL = _i.Word("hyg.AGREED_GOAL", "Goal")  # words: draft
AGREED_NO_GOAL = _i.Word("hyg.AGREED_NO_GOAL", "No agreed goal yet")  # words: draft
AGREED_DECISIONS = _i.Word("hyg.AGREED_DECISIONS", "Decisions")  # words: draft
AGREED_BOUNDARIES = _i.Word("hyg.AGREED_BOUNDARIES", "Boundaries")  # words: draft
AGREED_CHECKS = _i.Word("hyg.AGREED_CHECKS", "Checks")  # words: draft
AGREED_FAILED_TRIES = _i.Word("hyg.AGREED_FAILED_TRIES", "Tried and failed")  # words: draft
AGREED_REVISION_NEGATIVE = _i.Word("hyg.AGREED_REVISION_NEGATIVE", "Revision must be 0 or greater.")  # words: draft
AGREED_REVISION_NEEDS_EDIT = _i.Word("hyg.AGREED_REVISION_NEEDS_EDIT", "Use --revision with --goal, --decision, --boundary, or --clear-failed.")  # words: draft
AGREED_CLEAR_FAILED_EMPTY = _i.Word("hyg.AGREED_CLEAR_FAILED_EMPTY", "Name the failed attempt ID to clear: --clear-failed ID.")  # words: draft
DIFF_EMPTY = _i.Word("hyg.DIFF_EMPTY", "No changes to show.")  # words: draft
AGREED_OLD_HELPER = _i.Word("hyg.AGREED_OLD_HELPER", "Update Hypergravity on your computer to use this command.")  # words: draft
AGREED_REPLACE_CONFIRM = _i.Word("hyg.AGREED_REPLACE_CONFIRM", "Replace these items?")  # words: draft


# Warning before or after replacing existing decisions or boundaries.
def agreed_replaces(kind: str) -> str:
    return _i.t("hyg.agreed_replaces", "Replaces existing {kind}. Dropped:", kind=kind)  # words: draft

# Labels and messages for `hyg review`.
REVIEW_TEST_GUARD = _i.Word("hyg.REVIEW_TEST_GUARD", "Test issues")  # words: draft
REVIEW_BLOCKED = _i.Word("hyg.REVIEW_BLOCKED", "blocks merge")  # words: draft
REVIEW_WARNING = _i.Word("hyg.REVIEW_WARNING", "warning")  # words: draft
REVIEW_READ_FIRST = _i.Word("hyg.REVIEW_READ_FIRST", "Read first")  # words: draft
REVIEW_NOTES = _i.Word("hyg.REVIEW_NOTES", "Review")  # words: draft
REVIEW_STALE = _i.Word("hyg.REVIEW_STALE", "out of date after edits")  # words: draft
REVIEW_RUNNING = _i.Word("hyg.REVIEW_RUNNING", "Reviewing changes against the goal")  # words: draft
REVIEW_LOST_CONNECTION = _i.Word("hyg.REVIEW_LOST_CONNECTION", "Lost connection to Hypergravity while reviewing.")  # words: draft
REVIEW_TIMED_OUT = _i.Word("hyg.REVIEW_TIMED_OUT", "Review timed out.")  # words: draft
REVIEW_NONE = _i.Word("hyg.REVIEW_NONE", "No test issues, read-first places, or review notes")  # words: draft
REVIEW_TOUCH_LABELS = {  # words: draft
    "auth": _i.Word("hyg.REVIEW_TOUCH_LABELS", "sign-in"),
    "payment or billing": _i.Word("hyg.REVIEW_TOUCH_LABELS.2", "payment or billing"),
    "key": _i.Word("hyg.REVIEW_TOUCH_LABELS.3", "keys"),
    "database": _i.Word("hyg.REVIEW_TOUCH_LABELS.4", "database"),
    "runs a command": _i.Word("hyg.REVIEW_TOUCH_LABELS.5", "runs a command"),
    "address": _i.Word("hyg.REVIEW_TOUCH_LABELS.6", "network address"),
    "package": _i.Word("hyg.REVIEW_TOUCH_LABELS.7", "packages"),
    "build": _i.Word("hyg.REVIEW_TOUCH_LABELS.8", "build"),
    "agent": _i.Word("hyg.REVIEW_TOUCH_LABELS.9", "agent"),
    "deleted": _i.Word("hyg.REVIEW_TOUCH_LABELS.10", "deleted"),
    "interface": _i.Word("hyg.REVIEW_TOUCH_LABELS.11", "interface"),
}


# Status line while `hyg review --run` waits for a named reviewer.
def review_running(agent: str) -> str:
    return _i.t("hyg.review_running", "Reviewing changes with {agent}", agent=agent)  # words: draft


# -------------------------------------------------------------------- glance

# Line under Sessions in `hyg help`. 80 characters at most.
# words: draft
HELP_LINK = _i.Word("hyg.HELP_LINK", "  hyg link [SESSION]     print a link, --message, --file, --line, --open")

# The part of `hyg help` about agent widgets. 80 characters in a line at most.
# words: draft
HELP_WITH_WIDGETS = _i.Word("hyg.HELP_WITH_WIDGETS", """\
Widgets
  hyg widget ls          list saved agent widgets
  hyg widget set SLOT    update a widget (--form metric|progress|list|status)
  hyg widget rm SLOT     remove a saved agent widget""")

# Connected to an older helper without agent widget routes.
UPDATE_FOR_WIDGETS = _i.Word("hyg.UPDATE_FOR_WIDGETS", "Update Hypergravity on your computer to use agent widgets.")  # words: draft

# Usage errors for `hyg widget`.
WIDGET_USAGE = _i.Word("hyg.WIDGET_USAGE", "Use hyg widget ls, hyg widget set SLOT --form ..., or hyg widget rm SLOT.")  # words: draft
WIDGET_SET_USAGE = (  # words: draft
    _i.Word("hyg.WIDGET_SET_USAGE", "Name a widget slot and form: "
    "hyg widget set SLOT --form metric|progress|list|status --title TITLE.")
)
WIDGET_RM_USAGE = _i.Word("hyg.WIDGET_RM_USAGE", "Name one widget slot to remove: hyg widget rm SLOT.")  # words: draft
WIDGET_ITEM_USAGE = _i.Word("hyg.WIDGET_ITEM_USAGE", "Use --item LABEL=VALUE for list rows.")  # words: draft

# Empty state and status labels for `hyg widget ls`.
WIDGET_NONE = _i.Word("hyg.WIDGET_NONE", "No agent widgets saved")  # words: draft
WIDGET_OUT_OF_DATE = _i.Word("hyg.WIDGET_OUT_OF_DATE", "out of date")  # words: draft


# Shown after `hyg widget rm SLOT`.
def widget_removed(slot: str) -> str:
    return _i.t("hyg.widget_removed", "Removed widget {slot}.", slot=slot)  # words: draft


# Validation errors for `hyg link`.
LINK_FLAG_CONFLICT = _i.Word("hyg.LINK_FLAG_CONFLICT", "Use either --message or --file, not both.")  # words: draft
LINK_LINE_NEEDS_FILE = _i.Word("hyg.LINK_LINE_NEEDS_FILE", "Use --line together with --file.")  # words: draft
LINK_BAD_MESSAGE = _i.Word("hyg.LINK_BAD_MESSAGE", "Message ID isn’t valid.")  # words: draft
LINK_BAD_LINE = _i.Word("hyg.LINK_BAD_LINE", "Line must be a positive whole number.")  # words: draft
LINK_BAD_FILE_PATH = _i.Word("hyg.LINK_BAD_FILE_PATH", "File path must stay inside the session’s folder.")  # words: draft
LINK_BAD_SESSION_ID = _i.Word("hyg.LINK_BAD_SESSION_ID", "Session ID isn’t valid.")  # words: draft


# ------------------------------------------------------------------ moving in

# Help lines under This Mac in `hyg help`. 80 characters in a line at most.
# words: draft
HELP_WITH_MOVING_IN = _i.Word("hyg.HELP_WITH_MOVING_IN", """\
  hyg import           list or continue past tool conversations
  hyg keys             show shortcuts, --custom, --check, --json""")

# Shown when an older Hypergravity on this Mac does not have /api/imports.
UPDATE_FOR_IMPORTS = _i.Word("hyg.UPDATE_FOR_IMPORTS", "Update Hypergravity on your computer to import past conversations.")  # words: draft

# Status line while `hyg import --scan` scans local tool histories.
IMPORT_SCANNING = _i.Word("hyg.IMPORT_SCANNING", "Scanning this computer")  # words: draft

# Empty states and hints for `hyg import`.
IMPORT_NOTHING_SCANNED = _i.Word("hyg.IMPORT_NOTHING_SCANNED", "Nothing scanned yet. Hypergravity only looks in other tools when you ask.")  # words: draft
IMPORT_SCAN_HINT = _i.Word("hyg.IMPORT_SCAN_HINT", "Scan with: hyg import --scan")  # words: draft
IMPORT_NO_MATCH = _i.Word("hyg.IMPORT_NO_MATCH", "No matching conversations")  # words: draft
IMPORT_NONE_FOUND = _i.Word("hyg.IMPORT_NONE_FOUND", "No conversations found in scanned tools")  # words: draft

# Resume mode labels shown under each conversation row in `hyg import`.
IMPORT_NATIVE_RESUME = _i.Word("hyg.IMPORT_NATIVE_RESUME", "Resumes directly")  # words: draft
IMPORT_SUMMARY_RESUME = _i.Word("hyg.IMPORT_SUMMARY_RESUME", "Starts with summary and file link")  # words: draft
IMPORT_ALREADY_IN = _i.Word("hyg.IMPORT_ALREADY_IN", "Already in Hypergravity")  # words: draft

# Fallback group label when a conversation has no project path.
IMPORT_OTHER_PROJECT = _i.Word("hyg.IMPORT_OTHER_PROJECT", "Other")  # words: draft

# Argument errors for `hyg import`.
IMPORT_FLAG_CONFLICT = _i.Word("hyg.IMPORT_FLAG_CONFLICT", "Use --continue by itself, not with --scan or --search.")  # words: draft
IMPORT_CONTINUE_USAGE = _i.Word("hyg.IMPORT_CONTINUE_USAGE", "Name a conversation ID: hyg import --continue ID.")  # words: draft
IMPORT_SEARCH_USAGE = _i.Word("hyg.IMPORT_SEARCH_USAGE", "Enter words to search: hyg import --search WORDS.")  # words: draft
IMPORT_FILE_MISSING_CLI = (  # words: draft
    _i.Word("hyg.IMPORT_FILE_MISSING_CLI", "Original file was removed. Use Hypergravity on your computer or iPhone to start from a saved summary, if available.")
)


# Summary line printed after `hyg import --scan`.
def import_scan_summary(total: int, updated: int, skipped: int) -> str:
    parts = [count(total, "conversation"), _i.t("hyg.import_scan_summary", "{updated} updated", updated=_i.number(updated, ","))]
    if skipped:
        parts.append(_i.t("hyg.import_scan_summary.2", "{skipped} skipped", skipped=_i.number(skipped, ",")))
    return _i.listed(parts) + "."  # words: draft


# Footer line when `hyg import` has more matches than one page shows.
def import_more(remaining: int) -> str:
    return _i.t("hyg.import_more", "{remaining} more. Narrow with: hyg import --search WORDS", remaining=_i.number(remaining, ","))  # words: draft


# Detail line printed after `hyg import --continue ID`.
def import_continued_note(resume_kind: str, folder: str, sid: str, *, already: bool) -> str:
    if already:
        if sid:
            return _i.t("hyg.import_continued_note", "{IMPORT_ALREADY_IN}. Open with hyg go -s {sid}.", IMPORT_ALREADY_IN=__getattr__("IMPORT_ALREADY_IN"), sid=sid)  # words: draft
        return _i.t("hyg.import_continued_note.2", "{IMPORT_ALREADY_IN}.", IMPORT_ALREADY_IN=__getattr__("IMPORT_ALREADY_IN"))  # words: draft
    label = __getattr__("IMPORT_NATIVE_RESUME") if resume_kind == "native" else __getattr__("IMPORT_SUMMARY_RESUME")
    where = _i.t("hyg.import_continued_note.3", " in {folder}", folder=folder) if folder else ""
    follow = _i.t("hyg.import_continued_note.4", ". Continue with hyg go -s {sid}.", sid=sid) if sid else "."
    return _i.t("hyg.import_continued_note.5", "{label}{where}{follow}", label=label, where=where, follow=follow)  # words: draft


# Labels and status notes for `hyg keys`.
KEYS_UNBOUND = _i.Word("hyg.KEYS_UNBOUND", "Not set")  # words: draft
KEYS_CUSTOM_TAG = _i.Word("hyg.KEYS_CUSTOM_TAG", "custom")  # words: draft
KEYS_NONE = _i.Word("hyg.KEYS_NONE", "No shortcuts")  # words: draft
KEYS_BAD_RESPONSE = _i.Word("hyg.KEYS_BAD_RESPONSE", "Couldn’t read shortcuts from Hypergravity.")  # words: draft
KEYS_NO_CUSTOM = _i.Word("hyg.KEYS_NO_CUSTOM", "No custom shortcuts")  # words: draft
KEYS_CHECK_OK = _i.Word("hyg.KEYS_CHECK_OK", "All shortcuts are valid")  # words: draft
KEYS_LOCAL_OFFLINE = _i.Word("hyg.KEYS_LOCAL_OFFLINE", "Hypergravity isn’t running. Reading local keybindings.json.")  # words: draft
KEYS_LOCAL_OLD = _i.Word("hyg.KEYS_LOCAL_OLD", "Hypergravity is older than this version of hyg. Reading local keybindings.json.")  # words: draft
KEYS_LOCAL_UNREACHABLE = _i.Word("hyg.KEYS_LOCAL_UNREACHABLE", "Couldn’t reach Hypergravity. Reading local keybindings.json.")  # words: draft


# ----------------------------------------------------------- preview and proof

# Section in `hyg help` for `hyg preview` and `hyg proof`. 72 chars max per line.
# words: draft
HELP_PREVIEW = _i.Word("hyg.HELP_PREVIEW", """\
Preview
  hyg preview [SESSION]  app address, allowed sites, running simulators
  hyg proof [SESSION]    whether proof matches current files, --json""")

# Shown when `hyg preview` or `hyg proof` runs against an older helper.
PREVIEW_UPDATE_MAC = _i.Word("hyg.PREVIEW_UPDATE_MAC", "Update Hypergravity on your computer to use Preview and Proof.")  # words: draft

# Shown by `hyg preview` when no project server port is running.
PREVIEW_EMPTY = _i.Word("hyg.PREVIEW_EMPTY", "No running app found for this project")  # words: draft

# Section headings and labels for `hyg preview`.
PREVIEW_URL = _i.Word("hyg.PREVIEW_URL", "Address")  # words: draft
PREVIEW_ORIGINS = _i.Word("hyg.PREVIEW_ORIGINS", "Allowed sites")  # words: draft
PREVIEW_SIMULATORS = _i.Word("hyg.PREVIEW_SIMULATORS", "Running simulators")  # words: draft
PREVIEW_NONE = _i.Word("hyg.PREVIEW_NONE", "None")  # words: draft
PREVIEW_SIM_FREE = _i.Word("hyg.PREVIEW_SIM_FREE", "available")  # words: draft
PREVIEW_SIM_IN_USE = _i.Word("hyg.PREVIEW_SIM_IN_USE", "in use")  # words: draft
PREVIEW_SIM_SELECTED = _i.Word("hyg.PREVIEW_SIM_SELECTED", "selected")  # words: draft


# Port list shown beside the preview URL when multiple ports run or URL is external.
def preview_ports(ports: list[int]) -> str:
    label = _i.tn("hyg.preview_ports", len(ports), {"one": "port", "other": "ports"})
    return _i.t("hyg.preview_ports.2", "{label} {value}", label=label, value=_i.listed(str(port) for port in ports))  # words: draft


# Status lines and labels for `hyg proof`.
PROOF_CURRENT = _i.Word("hyg.PROOF_CURRENT", "Proof is current")  # words: draft
PROOF_STALE = _i.Word("hyg.PROOF_STALE", "Out of date after edits")  # words: draft
PROOF_UNKNOWN = _i.Word("hyg.PROOF_UNKNOWN", "Couldn’t confirm whether proof is current.")  # words: draft
PROOF_MISSING = _i.Word("hyg.PROOF_MISSING", "No proof captured yet")  # words: draft
PROOF_SIGN_IN_WARN = _i.Word("hyg.PROOF_SIGN_IN_WARN", "Captured while signed in. Keep private.")  # words: draft
PROOF_TREE = _i.Word("hyg.PROOF_TREE", "Tree")  # words: draft
PROOF_BEFORE_TREE = _i.Word("hyg.PROOF_BEFORE_TREE", "Before")  # words: draft
PROOF_CURRENT_TREE = _i.Word("hyg.PROOF_CURRENT_TREE", "Current")  # words: draft
PROOF_CAPTURES = {  # words: draft
    "before": _i.Word("hyg.PROOF_CAPTURES", "before"),
    "after": _i.Word("hyg.PROOF_CAPTURES.2", "after"),
    "recording": _i.Word("hyg.PROOF_CAPTURES.3", "recording"),
}


# Warning on stderr when `hyg proof` falls back after /changes fails.
def proof_changes_warning(reason: str) -> str:
    return _i.t("hyg.proof_changes_warning", "Couldn’t check current files: {reason}", reason=reason)  # words: draft


# ----------------------------------------------------------------------- rules

# Section in `hyg help` for `hyg rules`. 80 characters in a line at most.
# words: draft
HELP_WITH_RULES = _i.Word("hyg.HELP_WITH_RULES", """\
Rules
  hyg rules              list rules, held steps, and suggestions
  hyg rules new TEXT     preview and create a rule from one sentence
  hyg rules show ID      show rule details, file changes, and held steps
  hyg rules on|off ID    turn a rule on or off
  hyg rules run ID       run a rule once now
  hyg rules approve ID [STEP]  review and decide a held or uncertain step
  hyg rules pause|resume pause or resume all rules
  hyg rules history ID   show recent runs, --limit N, --offset N
  hyg rules suggest      list suggestions, or --accept, --later, or --never ID""")

# Shown when an older Hypergravity helper does not expose /api/rules.
RULES_UPDATE_MAC = _i.Word("hyg.RULES_UPDATE_MAC", "Update Hypergravity on your computer to manage rules.")  # words: draft

# Usage and validation errors for `hyg rules`.
RULES_USAGE = (  # words: draft
    _i.Word("hyg.RULES_USAGE", "Use hyg rules [list|new|show|on|off|run|approve|pause|resume|history|suggest].")
)
RULES_NEW_USAGE = _i.Word("hyg.RULES_NEW_USAGE", "Describe the rule: hyg rules new \"Every weekday at 8, ...\".")  # words: draft
RULES_SHOW_USAGE = _i.Word("hyg.RULES_SHOW_USAGE", "Name one rule: hyg rules show ID.")  # words: draft
RULES_ON_USAGE = _i.Word("hyg.RULES_ON_USAGE", "Name one rule: hyg rules on ID.")  # words: draft
RULES_OFF_USAGE = _i.Word("hyg.RULES_OFF_USAGE", "Name one rule: hyg rules off ID.")  # words: draft
RULES_RUN_USAGE = _i.Word("hyg.RULES_RUN_USAGE", "Name one rule: hyg rules run ID.")  # words: draft
RULES_APPROVE_USAGE = _i.Word("hyg.RULES_APPROVE_USAGE", "Use hyg rules approve ID [STEP].")  # words: draft
RULES_PAUSE_USAGE = _i.Word("hyg.RULES_PAUSE_USAGE", "Use hyg rules pause without extra arguments.")  # words: draft
RULES_RESUME_USAGE = _i.Word("hyg.RULES_RESUME_USAGE", "Use hyg rules resume without extra arguments.")  # words: draft
RULES_HISTORY_USAGE = _i.Word("hyg.RULES_HISTORY_USAGE", "Use hyg rules history ID [--limit N] [--offset N].")  # words: draft
RULES_BAD_ID = _i.Word("hyg.RULES_BAD_ID", "That rule or step ID isn’t valid.")  # words: draft
RULES_HISTORY_LIMIT = _i.Word("hyg.RULES_HISTORY_LIMIT", "Limit must be between 1 and 200.")  # words: draft
RULES_HISTORY_OFFSET = _i.Word("hyg.RULES_HISTORY_OFFSET", "Offset must be 0 or greater.")  # words: draft
RULES_HISTORY_ONLY_FLAGS = _i.Word("hyg.RULES_HISTORY_ONLY_FLAGS", "--limit and --offset can only be used with hyg rules history.")  # words: draft

# Confirmation and terminal notices for `hyg rules`.
RULES_NEEDS_TERMINAL = _i.Word("hyg.RULES_NEEDS_TERMINAL", "Needs confirmation in a terminal.")  # words: draft
RULES_NOTHING_CHANGED = _i.Word("hyg.RULES_NOTHING_CHANGED", "Nothing changed.")  # words: draft
RULES_NEW_PROMPT = _i.Word("hyg.RULES_NEW_PROMPT", "Describe the rule in one sentence: ")  # words: draft
RULES_NEW_CONFIRM = _i.Word("hyg.RULES_NEW_CONFIRM", "Turn on this rule?")  # words: draft
RULES_RESUME_CONFIRM = _i.Word("hyg.RULES_RESUME_CONFIRM", "Resume all enabled rules?")  # words: draft
RULES_LIMITS_NOTE = (  # words: draft
    _i.Word("hyg.RULES_LIMITS_NOTE", "Works in its own copy. Asks before merging, publishing, or deleting outside it. "
    "After outside text, asks before every change. On Auto, also uses connected tools without asking. Some can send or post.")
)
RULES_WEBHOOK_SECRET_ONCE = (  # words: draft
    _i.Word("hyg.RULES_WEBHOOK_SECRET_ONCE", "Web message signing secret (shown once, save it now):")
)

# Headings and empty states for `hyg rules`.
RULES_TITLE = _i.Word("hyg.RULES_TITLE", "Rules")  # words: draft
RULES_EMPTY = _i.Word("hyg.RULES_EMPTY", "No rules yet. Create one with hyg rules new \"...\".")  # words: draft
RULES_WAITING = _i.Word("hyg.RULES_WAITING", "Waiting for you")  # words: draft
RULES_SUGGESTIONS = _i.Word("hyg.RULES_SUGGESTIONS", "Suggestions")  # words: draft
RULES_ACTIVE = _i.Word("hyg.RULES_ACTIVE", "On")  # words: draft
RULES_PAUSED = _i.Word("hyg.RULES_PAUSED", "Paused")  # words: draft
RULES_HISTORY_EMPTY = _i.Word("hyg.RULES_HISTORY_EMPTY", "No runs yet")  # words: draft
RULES_NO_HELD_STEPS = _i.Word("hyg.RULES_NO_HELD_STEPS", "No held or uncertain steps waiting for this rule")  # words: draft
RULES_RESUMED_ALL = _i.Word("hyg.RULES_RESUMED_ALL", "Resumed all rules.")  # words: draft
RULES_WOULD_HAVE_RUN = _i.Word("hyg.RULES_WOULD_HAVE_RUN", "Would have run")  # words: draft
RULES_PART_WHEN = _i.Word("hyg.RULES_PART_WHEN", "When")  # words: draft
RULES_PART_WHERE = _i.Word("hyg.RULES_PART_WHERE", "Project")  # words: draft
RULES_PART_WHO = _i.Word("hyg.RULES_PART_WHO", "Agent")  # words: draft
RULES_PART_MAY_DO = _i.Word("hyg.RULES_PART_MAY_DO", "Permissions")  # words: draft
RULES_PART_STOP = _i.Word("hyg.RULES_PART_STOP", "Stop when")  # words: draft
RULES_PART_STEPS = _i.Word("hyg.RULES_PART_STEPS", "Steps")  # words: draft
RULES_GH_MISSING = _i.Word("hyg.RULES_GH_MISSING", "GitHub CLI (gh) isn’t installed.")  # words: draft
RULES_GH_SIGNED_OUT = _i.Word("hyg.RULES_GH_SIGNED_OUT", "GitHub CLI (gh) isn’t signed in.")  # words: draft
RULES_HOOK_SECRET_SET = _i.Word("hyg.RULES_HOOK_SECRET_SET", "Signing secret saved")  # words: draft
RULES_HOOK_SECRET_MISSING = _i.Word("hyg.RULES_HOOK_SECRET_MISSING", "No signing secret saved")  # words: draft


def rule_turn_on_confirm(name: str) -> str:
    return _i.t("hyg.rule_turn_on_confirm", "Turn on “{name}”?", name=name)  # words: draft


def rule_run_confirm(name: str) -> str:
    return _i.t("hyg.rule_run_confirm", "Run “{name}” now?", name=name)  # words: draft


def rule_turned_on(name: str) -> str:
    return _i.t("hyg.rule_turned_on", "Turned on “{name}”.", name=name)  # words: draft


def rule_turned_off(name: str) -> str:
    return _i.t("hyg.rule_turned_off", "Turned off “{name}”.", name=name)  # words: draft


def rule_step_not_found(step_run_id: str, rule_id: str) -> str:
    return _i.t("hyg.rule_step_not_found", "No held step “{step_run_id}” is waiting for “{rule_id}”.", step_run_id=step_run_id, rule_id=rule_id)  # words: draft


def rule_multiple_held_steps(rule_id: str, step_ids: list[str]) -> str:
    listed = _i.listed(step_ids)
    return _i.t("hyg.rule_multiple_held_steps", "Multiple steps are waiting for “{rule_id}”. Specify one: {listed}", rule_id=rule_id, listed=listed)  # words: draft


def rule_approve_hint(rule_id: str, step_run_id: str) -> str:
    return _i.t("hyg.rule_approve_hint", "Review with: hyg rules approve {rule_id} {step_run_id}", rule_id=rule_id, step_run_id=step_run_id)  # words: draft


def rule_decision_sent(decision: str, rule_id: str) -> str:
    labels = {
        "allow": _i.t("hyg.rule_decision_sent", "Approved step for"),
        "deny": _i.t("hyg.rule_decision_sent.2", "Denied step for"),
        "mark_done": _i.t("hyg.rule_decision_sent.3", "Marked step done for"),
        "cancel": _i.t("hyg.rule_decision_sent.4", "Canceled run for"),
    }
    return _i.t("hyg.rule_decision_sent.6", "{value} “{rule_id}”.", value=labels.get(decision, _i.t("hyg.rule_decision_sent.5", 'Decided step for')), rule_id=rule_id)  # words: draft


def rule_question_hint(option_count: int, *, allow_custom: bool) -> str:
    parts: list[str] = []
    if option_count == 1:
        parts.append("1")
    elif option_count > 1:
        parts.append(_i.t("hyg.rule_question_hint", "1 to {option_count}", option_count=option_count))
    if allow_custom:
        parts.append(_i.t("hyg.rule_question_hint.2", "your answer"))
    parts.extend((_i.t("hyg.rule_question_hint.3", "n deny"), _i.t("hyg.rule_question_hint.4", "c cancel"), _i.t("hyg.rule_question_hint.5", "q quit")))
    lead = _i.t("hyg.rule_question_hint.6", "Enter ") if (option_count or not allow_custom) else _i.t("hyg.rule_question_hint.7", "Type ")
    return _i.t("hyg.rule_question_hint.8", "{lead}{value}.", lead=lead, value=_i.listed(parts))  # words: draft


def rule_timed_out(rule_id: str) -> str:
    return (  # words: draft
        _i.t("hyg.rule_timed_out", "Timed out waiting for “{rule_id}”. It may still be running on your computer. Check with hyg rules show {rule_id} before retrying.", rule_id=rule_id)
    )

# ----------------------------------------------------- terminal, actions, space

# Lines for `hyg help`. 80 characters in a line at most.
# words: draft
HELP_WITH_TERMINAL = _i.Word("hyg.HELP_WITH_TERMINAL", """\
Terminal and actions
  hyg terminal         list or open a shell in a session copy, --json
  hyg actions          list project actions, or run NAME
  hyg setup            show copy setup status, --retry to run again
  hyg space            show disk space used by copies, --clear""")

# Shown when an older Mac helper returns 404 for terminal, action, setup, or space routes.
# words: draft
UPDATE_FOR_TERMINAL = _i.Word("hyg.UPDATE_FOR_TERMINAL", "Update Hypergravity on your computer to use the terminal.")

# Shared messages for commands needing a yes or no in a terminal.
# words: draft
NEEDS_CONFIRMATION = _i.Word("hyg.NEEDS_CONFIRMATION", "Needs confirmation in a terminal.")
# words: draft
NOTHING_CHANGED = _i.Word("hyg.NOTHING_CHANGED", "Nothing changed.")

# `hyg terminal` messages.
# words: draft
TERMINAL_EMPTY = _i.Word("hyg.TERMINAL_EMPTY", "No terminals yet")
# words: draft
TERMINAL_PREVIOUS = _i.Word("hyg.TERMINAL_PREVIOUS", "Previous output, shell ended")
# words: draft
TERMINAL_END_ASK = _i.Word("hyg.TERMINAL_END_ASK", "End running shell?")
# words: draft
TERMINAL_NOT_ALLOWED = _i.Word("hyg.TERMINAL_NOT_ALLOWED", "Terminal access isn’t enabled for this device.")
# words: draft
TERMINAL_NOT_FOUND = _i.Word("hyg.TERMINAL_NOT_FOUND", "Terminal not found.")
# words: draft
TERMINAL_BAD_ID = _i.Word("hyg.TERMINAL_BAD_ID", "That terminal ID isn’t valid.")
# words: draft
TERMINAL_DISCONNECTED = _i.Word("hyg.TERMINAL_DISCONNECTED", "Lost connection to the terminal.")
# words: draft
TERMINAL_USAGE = _i.Word("hyg.TERMINAL_USAGE", "Use hyg terminal [--list | --new [--title TEXT] | --id ID | --close ID [--keep-log]].")
# words: draft
TERMINAL_BAD_TITLE = _i.Word("hyg.TERMINAL_BAD_TITLE", "Enter a terminal title of 200 characters or fewer.")
# words: draft
TERMINAL_BAD_FLAG_ID = _i.Word("hyg.TERMINAL_BAD_FLAG_ID", "Name a terminal ID.")


# Shown when no terminal matches the ID given to `hyg terminal`.
# words: draft
def terminal_not_found(named: str) -> str:
    return _i.t("hyg.terminal_not_found", "No terminal matches “{named}”. List all with hyg terminal --list.", named=named)


# Shown after `hyg terminal --close` closes a terminal tab.
# words: draft
def terminal_closed(terminal_id: str) -> str:
    return _i.t("hyg.terminal_closed", "Closed terminal {terminal_id}.", terminal_id=terminal_id)


# `hyg actions` messages.
# words: draft
ACTIONS_TITLE = _i.Word("hyg.ACTIONS_TITLE", "Actions")
# words: draft
ACTIONS_FROM_T3 = _i.Word("hyg.ACTIONS_FROM_T3", "From t3.json")
# words: draft
ACTIONS_SUGGESTED = _i.Word("hyg.ACTIONS_SUGGESTED", "Suggested")
# words: draft
ACTIONS_EMPTY = _i.Word("hyg.ACTIONS_EMPTY", "No actions yet. Add t3.json or use suggestions.")
# words: draft
ACTIONS_USAGE = _i.Word("hyg.ACTIONS_USAGE", "Use hyg actions [--json] or hyg actions run NAME [--session ID] [--json].")
# words: draft
ACTIONS_RUN_USAGE = _i.Word("hyg.ACTIONS_RUN_USAGE", "Name the action to run: hyg actions run NAME.")
# words: draft
ACTIONS_TRUST_NOTE = _i.Word("hyg.ACTIONS_TRUST_NOTE", "Runs this exact command in the project folder. Asks again if t3.json changes.")
# words: draft
ACTIONS_TRUST_NEEDS_TERMINAL = _i.Word("hyg.ACTIONS_TRUST_NEEDS_TERMINAL", "Run hyg actions run in a terminal to approve this action.")
# words: draft
ACTIONS_CANNOT_TRUST = _i.Word("hyg.ACTIONS_CANNOT_TRUST", "Couldn’t approve this action. Update Hypergravity on your computer and try again.")
# words: draft
ACTIONS_NOT_TRUSTED = _i.Word("hyg.ACTIONS_NOT_TRUSTED", "needs approval")
# words: draft
ACTIONS_RUNS_ON_CREATE = _i.Word("hyg.ACTIONS_RUNS_ON_CREATE", "runs on new copy")


# Shown when no action matches NAME in `hyg actions run NAME`.
# words: draft
def action_not_found(named: str) -> str:
    return _i.t("hyg.action_not_found", "No action matches “{named}”. List all with hyg actions.", named=named)


# Confirmation question before approving and running an untrusted action.
# words: draft
def action_trust_ask(name: str) -> str:
    return _i.t("hyg.action_trust_ask", "Allow “{name}” to run on your computer?", name=name)


# Shown after a foreground action exits non-zero.
# words: draft
def action_failed(name: str, exit_code: int | None) -> str:
    if isinstance(exit_code, int) and not isinstance(exit_code, bool):
        return _i.t("hyg.action_failed", "{name} exited with code {exit_code}.", name=name, exit_code=exit_code)
    return _i.t("hyg.action_failed.2", "{name} failed.", name=name)


# `hyg setup` messages.
# words: draft
SETUP_READY = _i.Word("hyg.SETUP_READY", "Copy setup ready")
# words: draft
SETUP_IDLE = _i.Word("hyg.SETUP_IDLE", "No copy setup has run yet")


# Shown while copy setup is still running.
# words: draft
def setup_running(step: str | None) -> str:
    return _i.t("hyg.setup_running", "Setting up copy, running {step}", step=step) if step else _i.t("hyg.setup_running.2", "Setting up copy")


# Shown when copy setup failed.
# words: draft
def setup_failed(why: str | None) -> str:
    return _i.t("hyg.setup_failed", "Setup failed: {why}. Copy is ready.", why=why) if why else _i.t("hyg.setup_failed.2", "Setup failed. Copy is ready.")


# `hyg space` messages.
# words: draft
SPACE_EMPTY = _i.Word("hyg.SPACE_EMPTY", "No extra copies on disk")
# words: draft
SPACE_NOTHING_TO_CLEAR = _i.Word("hyg.SPACE_NOTHING_TO_CLEAR", "No package or build folders to clear")
# words: draft
SPACE_CLEAR_NOTE = _i.Word("hyg.SPACE_CLEAR_NOTE", "Removes only reinstallable package and build folders. Uncommitted changes stay untouched.")


# Headline for `hyg space`.
# words: draft
def space_summary(copies: int, size: str) -> str:
    return _i.t("hyg.space_summary", "1 copy uses {size}", size=size) if copies == 1 else _i.t("hyg.space_summary.2", "{copies} copies use {size}", copies=_i.number(copies, ","), size=size)


# Subline for `hyg space`.
# words: draft
def space_clearable(size: str) -> str:
    return _i.t("hyg.space_clearable", "{size} in package and build folders, work stays safe", size=size)


# Confirmation question before `hyg space --clear` removes caches.
# words: draft
def space_clear_ask(size: str, copies: int) -> str:
    return _i.t("hyg.space_clear_ask", "Clear {size} from {count}?", size=size, count=count(copies, 'copy', 'copies'))


# Shown when more cache folders exist beyond the top 10.
# words: draft
def space_and_more(number: int) -> str:
    return _i.t("hyg.space_and_more", "and {number} more", number=_i.number(number, ","))


# Shown after `hyg space --clear` deletes folders.
# words: draft
def space_cleared(size: str, folders: int) -> str:
    return _i.t("hyg.space_cleared", "Cleared {size} from {count}.", size=size, count=count(folders, 'folder'))

SETUP_REVIEW = _i.Word("hyg.SETUP_REVIEW", "Review setup commands with hyg setup --retry.")  # words: draft
ACTIONS_RUNS_ON_SETTLE = _i.Word("hyg.ACTIONS_RUNS_ON_SETTLE", "runs when merged into main")  # words: draft

# ------------------------------------------------ limits, races, and split work

# Help lines inserted into `hyg help`. 80 characters in a line at most.
# words: draft
HELP_WORKERS_GO = _i.Word("hyg.HELP_WORKERS_GO", "                       --clean starts fresh with agreed goal")
# words: draft
HELP_WORKERS_LAND = _i.Word("hyg.HELP_WORKERS_LAND", "                       --group [ID] merges a split plan into the target branch")
# words: draft
HELP_WITH_WORKERS = _i.Word("hyg.HELP_WITH_WORKERS", """\
Limits, races, and split plans
  hyg usage --by model  see daily tokens and estimated API costs
  hyg workers          show limits, pacing, record, and 7-day usage
                       --project PATH, --days N, --hand-over on|off, --json
  hyg race -a A -a B "prompt"  run the same task on 2 or 3 agents
  hyg race keep ID [SESSION]   keep one race copy as the winner
  hyg race remove-loser ID     remove losing race copies after confirming
  hyg split [SESSION]  draft a split plan, --start [ID] to run it""")

# Older helper without Step 5 routes.
UPDATE_FOR_WORKERS = _i.Word("hyg.UPDATE_FOR_WORKERS", "Update Hypergravity on your computer to use limits, races, and split plans.")  # words: draft
GO_CLEAN_OLD_HELPER = _i.Word("hyg.GO_CLEAN_OLD_HELPER", "Update Hypergravity on your computer to use clean handover.")  # words: draft
GO_CLEAN_AGENT_REQUIRED = _i.Word("hyg.GO_CLEAN_AGENT_REQUIRED", "Choose an agent with -a to start clean.")  # words: draft
GO_CLEAN_EXTRA_ARGS = _i.Word("hyg.GO_CLEAN_EXTRA_ARGS", "Use hyg go --clean -a AGENT without extra message or model flags.")  # words: draft

# Labels and messages for `hyg workers`.
WORKERS_NONE = _i.Word("hyg.WORKERS_NONE", "No agents found")  # words: draft
WORKERS_NO_RECORD = _i.Word("hyg.WORKERS_NO_RECORD", "No finished sessions yet")  # words: draft
WORKERS_NO_COST = _i.Word("hyg.WORKERS_NO_COST", "Doesn’t report cost")  # words: draft
WORKERS_PACING_AHEAD = _i.Word("hyg.WORKERS_PACING_AHEAD", "Running ahead of pace")  # words: draft
WORKERS_PACING_ROOM = _i.Word("hyg.WORKERS_PACING_ROOM", "Room for long work")  # words: draft
WORKERS_PACING_TIGHT = _i.Word("hyg.WORKERS_PACING_TIGHT", "Usage pace is tight")  # words: draft
WORKERS_AUTO_HANDOVER = _i.Word("hyg.WORKERS_AUTO_HANDOVER", "Hand over automatically when a limit is reached")  # words: draft
WORKERS_SUGGEST_LOCAL = _i.Word("hyg.WORKERS_SUGGEST_LOCAL", "Suggest a model on this computer when a limit is low")  # words: draft
WORKERS_DAYS_INVALID = _i.Word("hyg.WORKERS_DAYS_INVALID", "Use a whole number of days from 1 to 365.")  # words: draft
WORKERS_FLAGS_WITH_HANDOVER = _i.Word("hyg.WORKERS_FLAGS_WITH_HANDOVER", "Use --hand-over by itself, without --project or --days.")  # words: draft
WORKERS_AGENT_STATES = {  # words: draft
    "signed_out": _i.Word("hyg.WORKERS_AGENT_STATES", "signed out"),
    "missing": _i.Word("hyg.WORKERS_AGENT_STATES.2", "not installed"),
    "checking": _i.Word("hyg.WORKERS_AGENT_STATES.3", "checking status"),
    "too_old": _i.Word("hyg.WORKERS_AGENT_STATES.4", "needs update"),
    "error": _i.Word("hyg.WORKERS_AGENT_STATES.5", "not responding"),
}


def workers_usage_heading(days: int) -> str:
    return _i.t("hyg.workers_usage_heading", "Usage, last {count}", count=count(days, 'day'))  # words: draft


def workers_no_usage(days: int) -> str:
    return _i.t("hyg.workers_no_usage", "No usage recorded in the last {count}", count=count(days, 'day'))  # words: draft


def workers_handover_set(enabled: bool) -> str:
    return _i.t("hyg.workers_handover_set.3", "Auto handover is {value}", value=_i.t("hyg.workers_handover_set", 'on') if enabled else _i.t("hyg.workers_handover_set.2", 'off'))  # words: draft


# Labels and messages for `hyg race`.
RACE_USAGE = (  # words: draft
    _i.Word("hyg.RACE_USAGE", 'Use hyg race -a AGENT -a AGENT "prompt", hyg race keep ID [SESSION], or hyg race remove-loser ID.')
)
RACE_AGENTS_COUNT = _i.Word("hyg.RACE_AGENTS_COUNT", "Choose 2 or 3 agents with -a.")  # words: draft
RACE_MODELS_COUNT = _i.Word("hyg.RACE_MODELS_COUNT", "Pass one -m per -a, or omit -m to use each agent’s default.")  # words: draft
RACE_PROMPT_REQUIRED = _i.Word("hyg.RACE_PROMPT_REQUIRED", 'Include a prompt: hyg race -a codex -a claude "your task".')  # words: draft
RACE_ID_REQUIRED = _i.Word("hyg.RACE_ID_REQUIRED", "Specify a race ID.")  # words: draft
RACE_SELECT_ID = _i.Word("hyg.RACE_SELECT_ID", "Multiple races match. Specify one by ID.")  # words: draft
RACE_BAD_ID = _i.Word("hyg.RACE_BAD_ID", "Race ID isn’t valid.")  # words: draft
RACE_KEEPING = _i.Word("hyg.RACE_KEEPING", "Keeping")  # words: draft
RACE_REMOVING = _i.Word("hyg.RACE_REMOVING", "Removing")  # words: draft
RACE_KEEP_USAGE = _i.Word("hyg.RACE_KEEP_USAGE", "Use hyg race keep [RACE] [SESSION].")  # words: draft
RACE_REMOVE_USAGE = _i.Word("hyg.RACE_REMOVE_USAGE", "Use hyg race remove-loser [RACE] [SESSION].")  # words: draft
RACE_NEEDS_WINNER = _i.Word("hyg.RACE_NEEDS_WINNER", "Choose a winner first with hyg race keep.")  # words: draft
RACE_COPY_REMOVED = _i.Word("hyg.RACE_COPY_REMOVED", "Copy removed")  # words: draft
RACE_RECOMMENDED = _i.Word("hyg.RACE_RECOMMENDED", "recommended")  # words: draft
RACE_KEPT = _i.Word("hyg.RACE_KEPT", "kept")  # words: draft
RACE_UNKNOWN_SESSION = _i.Word("hyg.RACE_UNKNOWN_SESSION", "Specify which session to keep.")  # words: draft
RACE_NO_SESSION_MATCH = _i.Word("hyg.RACE_NO_SESSION_MATCH", "No copy in this race matches that session or agent.")  # words: draft
RACE_MANY_SESSION_MATCH = _i.Word("hyg.RACE_MANY_SESSION_MATCH", "Multiple copies in this race match. Specify one by session ID.")  # words: draft
RACE_NO_LOSER_MATCH = _i.Word("hyg.RACE_NO_LOSER_MATCH", "No losing copy in this race matches that session or agent.")  # words: draft
RACE_ACTION_FLAGS = _i.Word("hyg.RACE_ACTION_FLAGS", "Don’t combine -a, -m, --mode, or --effort with keep, remove-loser, or a race ID.")  # words: draft


def race_confirm_remove(losing_count: int) -> str:
    if losing_count == 1:
        return _i.t("hyg.race_confirm_remove", "Remove the losing copy and set aside its session?")  # words: draft
    return _i.t("hyg.race_confirm_remove.2", "Remove {count} and set aside their sessions?", count=count(losing_count, 'losing copy', 'losing copies'))  # words: draft


# Labels and messages for `hyg split` and `hyg land --group`.
SPLIT_USAGE = _i.Word("hyg.SPLIT_USAGE", "Use hyg split [SESSION] or hyg split --start [ID].")  # words: draft
SPLIT_BAD_ID = _i.Word("hyg.SPLIT_BAD_ID", "Split plan ID isn’t valid.")  # words: draft
SPLIT_NO_GROUPS = _i.Word("hyg.SPLIT_NO_GROUPS", "No draft split plans found in this folder.")  # words: draft
SPLIT_SELECT_GROUP = _i.Word("hyg.SPLIT_SELECT_GROUP", "Multiple split plans match. Specify one by ID.")  # words: draft
SPLIT_ALREADY_STARTED = _i.Word("hyg.SPLIT_ALREADY_STARTED", "This split plan has already started.")  # words: draft
SPLIT_START_FLAGS = _i.Word("hyg.SPLIT_START_FLAGS", "Don’t combine --title, --target, or --mode with --start.")  # words: draft
SPLIT_PARTS_LABEL = _i.Word("hyg.SPLIT_PARTS_LABEL", "Parts")  # words: draft
SPLIT_TOUCHES = _i.Word("hyg.SPLIT_TOUCHES", "touches")  # words: draft
SPLIT_AFTER = _i.Word("hyg.SPLIT_AFTER", "after")  # words: draft
SPLIT_CLASH = _i.Word("hyg.SPLIT_CLASH", "may clash with")  # words: draft
GROUP_LAND_USAGE = _i.Word("hyg.GROUP_LAND_USAGE", "Use hyg land --group [PLAN].")  # words: draft
GROUP_LAND_NO_MESSAGE = _i.Word("hyg.GROUP_LAND_NO_MESSAGE", "Don’t combine -m with --group.")  # words: draft
GROUP_NO_READY = _i.Word("hyg.GROUP_NO_READY", "No split plan is ready to merge in this folder.")  # words: draft
GROUP_SELECT_READY = _i.Word("hyg.GROUP_SELECT_READY", "Multiple split plans are ready. Specify one by ID.")  # words: draft


def split_start_confirm(parts: int) -> str:
    return _i.t("hyg.split_start_confirm", "Start {count} in separate copies?", count=count(parts, 'part'))  # words: draft


def split_start_hint(group_id: str) -> str:
    return _i.t("hyg.split_start_hint", "Start with: hyg split --start {group_id}", group_id=group_id)  # words: draft


def race_keep_hint(race_id: str) -> str:
    return _i.t("hyg.race_keep_hint", "Keep one with: hyg race keep {race_id} SESSION", race_id=race_id)  # words: draft


def race_remove_hint(race_id: str) -> str:
    return _i.t("hyg.race_remove_hint", "Remove losing copies with: hyg race remove-loser {race_id}", race_id=race_id)  # words: draft


# Usage, confirmations, and status lines for `hyg rules suggest`.
RULES_SUGGEST_USAGE = (  # words: draft
    _i.Word("hyg.RULES_SUGGEST_USAGE", "Use hyg rules suggest [--accept ID | --later ID | --never ID] [-C FOLDER].")
)
RULES_SUGGEST_CONFLICT = _i.Word("hyg.RULES_SUGGEST_CONFLICT", "Use only one of --accept, --later, or --never.")  # words: draft
RULES_SUGGEST_ONLY_FLAGS = (  # words: draft
    _i.Word("hyg.RULES_SUGGEST_ONLY_FLAGS", "--accept, --later, and --never can only be used with hyg rules suggest.")
)
RULES_SUGGESTIONS_EMPTY = _i.Word("hyg.RULES_SUGGESTIONS_EMPTY", "No rule suggestions")  # words: draft
RULES_SUGGEST_FROM = _i.Word("hyg.RULES_SUGGEST_FROM", "From")  # words: draft
RULES_SUGGEST_SNOOZED = _i.Word("hyg.RULES_SUGGEST_SNOOZED", "Snoozed suggestion for 14 days")  # words: draft
RULES_SUGGEST_MUTED = _i.Word("hyg.RULES_SUGGEST_MUTED", "Won’t suggest this rule again for this project.")  # words: draft


def rule_suggestion_not_found(suggestion_id: str) -> str:
    return _i.t("hyg.rule_suggestion_not_found", "Suggestion “{suggestion_id}” wasn’t found.", suggestion_id=suggestion_id)  # words: draft


def rule_suggestion_heading(project_name: str) -> str:
    return _i.t("hyg.rule_suggestion_heading", "Suggested rule for {project_name}", project_name=project_name) if project_name else _i.t("hyg.rule_suggestion_heading.2", "Suggested rule")  # words: draft


def rule_suggestion_add_to(target_file: str, sentence_text: str) -> str:
    return _i.t("hyg.rule_suggestion_add_to", "Add to {target_file}: “{sentence_text}”", target_file=target_file, sentence_text=sentence_text)  # words: draft


def rule_suggestion_accept_confirm(target_file: str) -> str:
    if target_file and target_file != "rule":
        return _i.t("hyg.rule_suggestion_accept_confirm", "Add this change to {target_file}?", target_file=target_file)  # words: draft
    return _i.t("hyg.rule_suggestion_accept_confirm.2", "Add this suggested rule?")  # words: draft


def rule_suggestion_accepted(target_file: str) -> str:
    return _i.t("hyg.rule_suggestion_accepted", "Added to {target_file}", target_file=target_file)  # words: draft


def rule_suggestion_rule_saved(name: str, rule_id: str) -> str:
    return _i.t("hyg.rule_suggestion_rule_saved", "Saved rule “{name}” ({rule_id})", name=name, rule_id=rule_id)  # words: draft


def rule_suggestion_hint(suggestion_id: str) -> str:
    return (  # words: draft
        _i.t("hyg.rule_suggestion_hint", "hyg rules suggest --accept {suggestion_id}, --later {suggestion_id}, or --never {suggestion_id}", suggestion_id=suggestion_id)
    )


# -------------------------------------------------------------- night and week

# Section in `hyg help` for `hyg night` and `hyg week`. 80 characters in a line at most.
# words: draft
HELP_WITH_NIGHT = _i.Word("hyg.HELP_WITH_NIGHT", """\
Night shift
  hyg night              queue, plan, start, or read tonight’s report
  hyg night add TEXT     queue task (-C, -a, --mode, --source, --ref, --title)
  hyg night rm ID        remove a queued task
  hyg night plan         preview order, agent fits, and do-not-touch list
  hyg night reorder ID   set queued task order (one or more IDs)
  hyg night settings     view or edit --morning, --disk-floor,
                         --only-when-idle
  hyg night start        confirm plan and start the night shift
  hyg night pause|stop   pause or stop the active shift
  hyg night report [ID]  read the morning report, --seen marks it read
  hyg week               last 7 days in main, wait times, checks, spend
                         --days N, -C FOLDER, --items METRIC, --json""")

# Shown when an older Hypergravity helper does not expose /api/night or /api/week.
NIGHT_UPDATE_MAC = _i.Word("hyg.NIGHT_UPDATE_MAC", "Update Hypergravity on your computer to use Night shift and Week.")  # words: draft

# Usage and validation messages for `hyg night`.
NIGHT_USAGE = (  # words: draft
    _i.Word("hyg.NIGHT_USAGE", "Use hyg night [status|plan|add|rm|reorder|settings|start|pause|stop|report].")
)
NIGHT_ADD_USAGE = _i.Word("hyg.NIGHT_ADD_USAGE", "Describe the task: hyg night add \"fix CSV header wrap\".")  # words: draft
NIGHT_RM_USAGE = _i.Word("hyg.NIGHT_RM_USAGE", "Name 1 task ID to remove: hyg night rm ID.")  # words: draft
NIGHT_REORDER_USAGE = _i.Word("hyg.NIGHT_REORDER_USAGE", "Name queued task IDs in order: hyg night reorder ID [ID...].")  # words: draft
NIGHT_REORDER_DUPLICATE = _i.Word("hyg.NIGHT_REORDER_DUPLICATE", "List each task ID only once.")  # words: draft
NIGHT_SETTINGS_USAGE = (  # words: draft
    _i.Word("hyg.NIGHT_SETTINGS_USAGE", "Use hyg night settings [--morning HOUR] [--disk-floor GB] "
    "[--only-when-idle | --anytime].")
)
NIGHT_IDLE_CONFLICT = _i.Word("hyg.NIGHT_IDLE_CONFLICT", "Use either --only-when-idle or --anytime, not both.")  # words: draft
NIGHT_MORNING_RANGE = _i.Word("hyg.NIGHT_MORNING_RANGE", "Choose an hour from 0 to 23.")  # words: draft
NIGHT_FLOOR_RANGE = _i.Word("hyg.NIGHT_FLOOR_RANGE", "Minimum free disk space must be between 1 and 100 GB.")  # words: draft
NIGHT_REPORT_USAGE = _i.Word("hyg.NIGHT_REPORT_USAGE", "Use hyg night report [SHIFT_ID] [--seen].")  # words: draft
NIGHT_BAD_ID = _i.Word("hyg.NIGHT_BAD_ID", "Task or shift ID isn’t valid.")  # words: draft
NIGHT_ADD_ONLY_FLAGS = (  # words: draft
    _i.Word("hyg.NIGHT_ADD_ONLY_FLAGS", "-a, --mode, --source, --ref, and --title can only be used with hyg night add.")
)
NIGHT_SETTINGS_ONLY_FLAGS = (  # words: draft
    _i.Word("hyg.NIGHT_SETTINGS_ONLY_FLAGS", "--morning, --disk-floor, --only-when-idle, and --anytime "
    "can only be used with hyg night settings.")
)
NIGHT_SEEN_ONLY_FLAG = _i.Word("hyg.NIGHT_SEEN_ONLY_FLAG", "--seen can only be used with hyg night report.")  # words: draft
NIGHT_NO_EXTRA_ARGS = _i.Word("hyg.NIGHT_NO_EXTRA_ARGS", "This command takes no extra arguments.")  # words: draft

# Confirmations and headings for `hyg night`.
NIGHT_TITLE = _i.Word("hyg.NIGHT_TITLE", "Night shift")  # words: draft
NIGHT_PLAN_HEADING = _i.Word("hyg.NIGHT_PLAN_HEADING", "Plan before starting")  # words: draft
NIGHT_RESUME_HEADING = _i.Word("hyg.NIGHT_RESUME_HEADING", "Resuming from last shift")  # words: draft
NIGHT_NEEDS_TERMINAL = _i.Word("hyg.NIGHT_NEEDS_TERMINAL", "Needs confirmation in a terminal.")  # words: draft
NIGHT_NOTHING_CHANGED = _i.Word("hyg.NIGHT_NOTHING_CHANGED", "Nothing changed.")  # words: draft
NIGHT_LOCAL_AGENT = _i.Word("hyg.NIGHT_LOCAL_AGENT", "Model on this computer")  # words: draft
NIGHT_UNREAD = _i.Word("hyg.NIGHT_UNREAD", "unread")  # words: draft
NIGHT_REPORT_TITLE = _i.Word("hyg.NIGHT_REPORT_TITLE", "Last night")  # words: draft
NIGHT_REPORT_READY = _i.Word("hyg.NIGHT_REPORT_READY", "Ready")  # words: draft
NIGHT_REPORT_NEEDS_YOU = _i.Word("hyg.NIGHT_REPORT_NEEDS_YOU", "Needs you")  # words: draft
NIGHT_REPORT_NOT_DONE = _i.Word("hyg.NIGHT_REPORT_NOT_DONE", "Not done")  # words: draft
NIGHT_REPORT_COST = _i.Word("hyg.NIGHT_REPORT_COST", "What it cost")  # words: draft
NIGHT_REPORT_MARKED_SEEN = _i.Word("hyg.NIGHT_REPORT_MARKED_SEEN", "Marked report as read")  # words: draft
NIGHT_REPORT_NOT_MARKED_SEEN = _i.Word("hyg.NIGHT_REPORT_NOT_MARKED_SEEN", "Couldn’t mark report as read.")  # words: draft
NIGHT_SHIFT_PAUSED = _i.Word("hyg.NIGHT_SHIFT_PAUSED", "Paused night shift")  # words: draft
NIGHT_SHIFT_STOPPED = _i.Word("hyg.NIGHT_SHIFT_STOPPED", "Stopped night shift")  # words: draft
NIGHT_SHIFT_STOPPING = _i.Word("hyg.NIGHT_SHIFT_STOPPING", "Stopping night shift")  # words: draft
NIGHT_SHIFT_FINISHED = _i.Word("hyg.NIGHT_SHIFT_FINISHED", "Night shift already finished.")  # words: draft
NIGHT_SETTINGS_SAVED = _i.Word("hyg.NIGHT_SETTINGS_SAVED", "Saved night shift settings")  # words: draft
NIGHT_NO_NOT_TOUCHED = _i.Word("hyg.NIGHT_NO_NOT_TOUCHED", "Won’t touch")  # words: draft


def night_task_added(task_id: str, title: str) -> str:
    return _i.t("hyg.night_task_added", "Added to the queue: {task_id}  {title}", task_id=task_id, title=title)  # words: draft


def night_task_removed(task_id: str) -> str:
    return _i.t("hyg.night_task_removed", "Removed task {task_id}", task_id=task_id)  # words: draft


def night_start_confirm(task_count: int, *, resuming: bool = False) -> str:
    verb = _i.t("hyg.night_start_confirm", "Resume") if resuming else _i.t("hyg.night_start_confirm.2", "Start")
    return _i.t("hyg.night_start_confirm.3", "{verb} night shift with {count}? Never merges or pushes.", verb=verb, count=count(task_count, 'task'))  # words: draft


def night_started(task_count: int) -> str:
    return _i.t("hyg.night_started", "Started night shift with {count}. Never merges or pushes.", count=count(task_count, 'task'))  # words: draft


def night_cost_line(label: str, tasks: int, cost_text: str) -> str:
    return _i.t("hyg.night_cost_line", "{label}, {count}, {cost_text}", label=label, count=count(tasks, 'task'), cost_text=cost_text)  # words: draft


def night_total_time(duration: str) -> str:
    return _i.t("hyg.night_total_time", "Total time {duration}", duration=duration)  # words: draft


def _floor_gigabytes(value: float) -> str:
    if value >= 99.95:
        if abs(value - round(value)) < 1e-9:
            return _i.number(value, ",.0f")
        return _i.number(value, ",.6f", trim=True)
    one_decimal = _i.number(value, ".1f")
    if abs(value - round(value, 1)) < 1e-9:
        return one_decimal
    # Keep extra precision so non-tenth floors like 4.96 or 4.91 never round onto free_gb.
    return _i.number(value, ".6f", trim=True)


def night_settings_line(
    morning_label: str | None,
    disk_floor_gb: float | None,
    only_when_idle: bool | None,
) -> str:
    parts: list[str] = []
    if morning_label:
        parts.append(_i.t("hyg.night_settings_line", "done by {morning_label}", morning_label=morning_label))
    if disk_floor_gb is not None:
        parts.append(_i.t("hyg.night_settings_line.2", "minimum free disk space {_floor_gigabytes} GB", _floor_gigabytes=_floor_gigabytes(disk_floor_gb)))
    if only_when_idle is not None:
        parts.append(_i.t("hyg.night_settings_line.3", "only when idle") if only_when_idle else _i.t("hyg.night_settings_line.4", "runs anytime (1 task while in use)"))
    if not parts:
        return ""
    line = _i.listed(parts)
    return _i.t("hyg.night_settings_line.5", "{value}{value2}", value=line[0].upper(), value2=line[1:])  # words: draft


def night_plan_summary(fits: int, waits: int, morning_label: str) -> str:
    return _i.t("hyg.night_plan_summary", "{fits} can run, {waits} waiting, done by {morning_label}", fits=_i.number(fits, ","), waits=_i.number(waits, ","), morning_label=morning_label)  # words: draft


def night_will_not_touch(items: list[str]) -> str:
    return _i.t("hyg.night_will_not_touch", "{NIGHT_NO_NOT_TOUCHED}: {value}.", NIGHT_NO_NOT_TOUCHED=__getattr__("NIGHT_NO_NOT_TOUCHED"), value=_i.listed(items))  # words: draft


# Usage and labels for `hyg week`.
WEEK_USAGE = _i.Word("hyg.WEEK_USAGE", "Use hyg week [--days N] [-C FOLDER] [--items METRIC [--limit N] [--offset N]].")  # words: draft
WEEK_DAYS_RANGE = _i.Word("hyg.WEEK_DAYS_RANGE", "Days must be between 1 and 365.")  # words: draft
WEEK_LIMIT_RANGE = _i.Word("hyg.WEEK_LIMIT_RANGE", "Limit must be between 1 and 200.")  # words: draft
WEEK_OFFSET_RANGE = _i.Word("hyg.WEEK_OFFSET_RANGE", "Offset must be 0 or greater.")  # words: draft
WEEK_ITEMS_ONLY_FLAGS = _i.Word("hyg.WEEK_ITEMS_ONLY_FLAGS", "--limit and --offset can only be used with --items.")  # words: draft
WEEK_METRIC_EMPTY = _i.Word("hyg.WEEK_METRIC_EMPTY", "Name a metric after --items.")  # words: draft
WEEK_NONE = _i.Word("hyg.WEEK_NONE", "None")  # words: draft
WEEK_ITEMS_EMPTY = _i.Word("hyg.WEEK_ITEMS_EMPTY", "No matching sessions.")  # words: draft
WEEK_DELETED = _i.Word("hyg.WEEK_DELETED", "deleted")  # words: draft


def week_title(days: int, project_name: str | None) -> str:
    scope = _i.t("hyg.week_title", ", {project_name}", project_name=project_name) if project_name else ""
    return _i.t("hyg.week_title.2", "Last {count}{scope}", count=count(days, 'day'), scope=scope)  # words: draft


def week_items_more(shown: int, total: int, next_offset: int) -> str:
    return _i.t("hyg.week_items_more", "Showing {shown} of {total}. Next page: --offset {next_offset}", shown=_i.number(shown, ","), total=_i.number(total, ","), next_offset=_i.number(next_offset, ","))  # words: draft


MORE_HELP = _i.Word("hyg.MORE_HELP", "More commands, see hyg help COMMAND\n  glance, pending, session, comments, parts, dictionary, groups, workers\n  issues, requests, publish, actions, files, environment, secret, folders\n  accounts, acp, endpoints, models, studio, settings, imports, web\n  devices, guests, hosts, places, connections, servers, skills, rules\n  terminals, simulators")  # words: draft
MORE_FLAGS = _i.Word("hyg.MORE_FLAGS", "Use -C DIR for the project. Repeat list options. Use --json for scripts.")  # words: draft
MORE_DONE = _i.Word("hyg.MORE_DONE", "Done.")  # words: draft
RAW_OUTPUT = _i.Word("hyg.RAW_OUTPUT", "Redirect the bytes to a file without --json. For details, use hyg doc info.")  # words: draft
RAW_FAILED = _i.Word("hyg.RAW_FAILED", "Couldn’t copy the full file. Check it with hyg doc info and try again.")  # words: draft
SURE_TERMINAL = _i.Word("hyg.SURE_TERMINAL", "Needs confirmation in a terminal. Review the action or rerun with --yes.")  # words: draft
SURE_OLDER = _i.Word("hyg.SURE_OLDER", "Update Hypergravity on your computer to check the details. Continue with this older version?")  # words: draft
SURE_HELP = _i.Word("hyg.SURE_HELP", "Use --yes in scripts. Without it, a required confirmation exits with code 3.")  # words: draft
SURE_MESSAGE = _i.Word("hyg.SURE_MESSAGE", "Choose a message with --before ID, or use hyg back in a terminal.")  # words: draft
SURE_YES = _i.Word("hyg.SURE_YES", "yes")  # words: draft
SURE_NO = _i.Word("hyg.SURE_NO", "no")  # words: draft
MORE_ENV = _i.Word("hyg.MORE_ENV", "Use hyg env to edit keys privately.")  # words: draft
MORE_INPUT = _i.Word("hyg.MORE_INPUT", "Pipe UTF-8 text for files save or environment paste. Keep secrets out of arguments.")  # words: draft
MORE_PRIVATE = _i.Word("hyg.MORE_PRIVATE", "Couldn’t save that value. Check the request in Hypergravity and try again.")  # words: draft
MORE_IMAGE = _i.Word("hyg.MORE_IMAGE", "Attach a PNG or JPEG with --image FILE. Use up to 4 MB in total.")  # words: draft
MORE_GROUPS = _i.Word("hyg.MORE_GROUPS", "Pass --parts as a JSON array of tasks. Each task needs a title.")  # words: draft


def more_confirm(command: str, target: str) -> str:
    return _i.t("hyg.more_confirm", "Run hyg {command} for {target}?", command=command, target=target)  # words: draft


MORE_SECRET = _i.Word("hyg.MORE_SECRET", "Pipe the key or pairing link, or enter it at the private prompt.")  # words: draft
MORE_HOOK = _i.Word("hyg.MORE_HOOK", "Use --key-file NEW_FILE to save the new hook key with owner-only access.")  # words: draft
MORE_HOOK_FAILED = _i.Word("hyg.MORE_HOOK_FAILED", "Check the hook in Rules. To replace the key again, choose a new writable file.")  # words: draft
MORE_REPLACE = _i.Word("hyg.MORE_REPLACE", "Some lines weren’t saved. Check the names and use --replaces NAME for each replacement.")  # words: draft
CLONE_CONFIRM = _i.Word("hyg.CLONE_CONFIRM", "Fetch this project?")  # words: draft


def clone_size(size: int) -> str:
    return _i.t("hyg.clone_size", "About {size} bytes", size=size)  # words: draft


UNPINNED = _i.Word("hyg.UNPINNED", "Unpinned")  # words: draft
UNARCHIVED = _i.Word("hyg.UNARCHIVED", "Unarchived")  # words: draft
__getattr__ = _i.constants(globals())


def more_usage(group: str) -> str:
    return _i.t("hyg.more_usage", "Check the arguments with hyg help {group}.", group=group)  # words: draft

HELP_UPDATES = _i.Word("hyg.HELP_UPDATES", "  hyg version          show current version and any available update\n  hyg update           review an update in Hypergravity on this computer")  # words: draft
UPDATE_OPEN = _i.Word("hyg.UPDATE_OPEN", "Open Hypergravity on this computer and check for updates in Settings.")  # words: draft
UPDATE_REVIEW = _i.Word("hyg.UPDATE_REVIEW", "Review in Hypergravity")  # words: draft
UPDATE_UNDO = _i.Word("hyg.UPDATE_UNDO", "You choose in Hypergravity. You can go back to the previous version in Settings for 14 days.")  # words: draft
UPDATE_CONTINUE = _i.Word("hyg.UPDATE_CONTINUE", "Continue in Hypergravity on this computer.")  # words: draft


def hyg_version(version: str) -> str:
    return _i.t("hyg.hyg_version", "hyg {version}", version=version)  # words: draft


def app_version(version: str) -> str:
    return _i.t("hyg.app_version", "Hypergravity {version}", version=version)  # words: draft


def update_ready(version: str) -> str:
    return _i.t("hyg.update_ready", "{version} is ready.", version=version)  # words: draft


def update_title(current: str, target: str) -> str:
    return _i.t("hyg.update_title", "Update from {current} to {target}?", current=current, target=target)  # words: draft


def update_size(size: str) -> str:
    return _i.t("hyg.update_size", "Downloads {size} MB. Hypergravity closes and reopens. Your sessions won’t be deleted.", size=size)  # words: draft


def update_check(current: str) -> str:
    return _i.t("hyg.update_check", "Check for updates to Hypergravity {current}?", current=current)  # words: draft

# `hyg asked`: the finished work held against what the person asked for.
ASKED_ALL_THERE = _i.Word("hyg.ASKED_ALL_THERE", "Everything you asked for is done")  # words: draft
ASKED_SETTLED = _i.Word("hyg.ASKED_SETTLED", "Nothing left to finish")  # words: draft
ASKED_UNCLEAR = _i.Word("hyg.ASKED_UNCLEAR", "Couldn’t check everything")  # words: draft
ASKED_NO_POINTS = _i.Word("hyg.ASKED_NO_POINTS", "No clear points to check")  # words: draft
ASKED_STALE = _i.Word("hyg.ASKED_STALE", "This is from before the latest changes. Run hyg asked --run to check again.")  # words: draft
ASKED_EXTRA = _i.Word("hyg.ASKED_EXTRA", "Changed without being asked")  # words: draft
ASKED_IN_THE_ANSWER = _i.Word("hyg.ASKED_IN_THE_ANSWER", "in the reply")  # words: draft
ASKED_NOT_YET = _i.Word("hyg.ASKED_NOT_YET", "Not checked yet. No agent or model is ready to check it.")  # words: draft
ASKED_SLOW = _i.Word("hyg.ASKED_SLOW", "Checking is taking a while. Run hyg asked again in a moment.")  # words: draft
ASKED_NO_SUCH_POINT = _i.Word("hyg.ASKED_NO_SUCH_POINT", "No point with that number.")  # words: draft
ASKED_FINISH_INTRO = _i.Word("hyg.ASKED_FINISH_INTRO", "These parts of my request aren’t done yet. Finish them.")  # words: draft
ASKED_FINISH_SEND = _i.Word("hyg.ASKED_FINISH_SEND", "Send this message?")  # words: draft


def asked_missing(missing: int, total: int) -> str:
    return _i.tn("hyg.asked_missing", total, {"one": "{missing} of {n} point missing", "other": "{missing} of {n} points missing"}, missing=missing)  # words: draft


def asked_not_yet(name: str) -> str:
    return _i.t("hyg.asked_not_yet", "Not checked yet. Run hyg asked --run to check it with {name}.", name=name)  # words: draft


def asked_reading(name: str) -> str:
    return _i.t("hyg.asked_reading", "Checking with {name}", name=name)  # words: draft


def asked_mark(answer: str) -> str:
    if answer == "done":
        return _i.t("hyg.asked_done", "done")  # words: draft
    if answer == "partly":
        return _i.t("hyg.asked_partly", "partly done")  # words: draft
    if answer == "missing":
        return _i.t("hyg.asked_missing_mark", "missing")  # words: draft
    if answer == "aside":
        return _i.t("hyg.asked_aside", "skipped")  # words: draft
    return _i.t("hyg.asked_unsure", "can’t tell")  # words: draft
