"""What happens in a session, in the words the apps use too. No name of a tool gets through."""

from __future__ import annotations

import functools
import json
import re
import sys
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

MODES = {
    "ask": "answers without changing files",
    "plan": "plans without changing files",
    "agent": "asks before editing files or running commands",
    "auto": "works without asking",
}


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
        return f"{whole} s"
    if whole < 3600:
        rest = f" {whole % 60} s" if whole % 60 else ""
        return f"{whole // 60} min{rest}"
    rest = f" {whole % 3600 // 60} min" if whole % 3600 // 60 else ""
    return f"{whole // 3600:,} h{rest}"


def sentence(text: str) -> str:
    """Keep a question mark or end with one period."""
    if text.endswith("?"):
        return text
    bare = text.rstrip(".")
    return f"{bare}." if bare else text


def count(number: int, one: str, many: str | None = None) -> str:
    return f"{number:,} {one if number == 1 else many or one + 's'}"


def number_of_gigabytes(value: float) -> str:
    return f"{value:,.0f}" if value >= 99.95 else f"{value:.1f}".removesuffix(".0")


def gigabytes(value: float) -> str:
    return f"{number_of_gigabytes(value)} GB"


@functools.lru_cache(maxsize=1)
def _mac_uses_24_hour() -> bool:
    """Whether macOS is set to a 24-hour clock."""
    if sys.platform != "darwin":
        return False
    try:
        import ctypes
        from ctypes import c_char_p, c_size_t, c_void_p

        ctypes.CDLL("/System/Library/Frameworks/Foundation.framework/Foundation")
        objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
        for name in ("objc_getClass", "sel_registerName", "objc_autoreleasePoolPush"):
            getattr(objc, name).restype = c_void_p
        objc.objc_getClass.argtypes = [c_char_p]
        objc.sel_registerName.argtypes = [c_char_p]
        objc.objc_autoreleasePoolPop.argtypes = [c_void_p]
        objc.objc_autoreleasePoolPop.restype = None

        def send(to: Any, sel: str, *args: Any, takes: tuple[Any, ...] = (), gives: Any = c_void_p) -> Any:
            if isinstance(to, str):
                to = objc.objc_getClass(to.encode())
            fn = ctypes.CFUNCTYPE(gives, c_void_p, c_void_p, *takes)(("objc_msgSend", objc))
            return fn(to, objc.sel_registerName(sel.encode()), *args)

        pool = objc.objc_autoreleasePoolPush()
        try:
            locale = send("NSLocale", "currentLocale")
            template = send("NSString", "stringWithUTF8String:", b"j", takes=(c_char_p,))
            if not locale or not template:
                return False
            fmt = send(
                "NSDateFormatter",
                "dateFormatFromTemplate:options:locale:",
                template,
                0,
                locale,
                takes=(c_void_p, c_size_t, c_void_p),
            )
            raw = send(fmt, "UTF8String", gives=c_char_p) if fmt else None
            if not raw:
                return False
            clean = re.sub(r"'[^']*'", "", raw.decode("utf-8", "ignore"))
            return "H" in clean or "k" in clean
        finally:
            objc.objc_autoreleasePoolPop(pool)
    except (OSError, AttributeError):
        return False


def uses_24_hour_clock() -> bool:
    return _mac_uses_24_hour()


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
        return f"{at:%H:%M}" if uses_24_hour_clock() else f"{at:%I:%M %p}".removeprefix("0")
    if days == 1:
        return "yesterday"
    return at.strftime("%A") if 1 < days < 7 else at.strftime("%b %-d")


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
    "Ran": "run", "Wrote": "write", "Changed": "change", "Read": "read", "Looked in": "look in", "Looked for": "look for",
    "Searched for": "search for", "Checked": "check", "Updated": "update", "Asked": "ask", "Used": "use",
    "Searched the web for": "search the web for", "Used another agent for": "use another agent for",
}  # fmt: skip
_CUT = {"Interrupted": ", stopped", "Cancelled": ", stopped", "Skipped": ", skipped", "Blocked": ", not allowed"}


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
        words, code = ("Running" if is_running else "Ran"), short_command(value("command"))
        code = code or "a command"
    elif name in ("write_file", "edit_file"):
        added, removed = lines_changed(tool.get("diff_preview"))
        is_new = name == "write_file" and not removed
        words = ("Writing" if is_running else "Wrote") if is_new else ("Changing" if is_running else "Changed")
        code = file or "a file"
    elif name == "read_file":
        words, code = ("Reading" if is_running else "Read"), file or "a file"
    elif name == "list_dir":
        words, code = ("Looking in" if is_running else "Looked in"), file or "the folder"
    elif name == "find_files":
        words, code = ("Looking for" if is_running else "Looked for"), value("pattern") or "files"
    elif name == "search_files":
        words, code = ("Searching for" if is_running else "Searched for"), value("query") or "text"
    elif name in ("git_status", "git_diff"):
        words, code = ("Checking" if is_running else "Checked"), "changes"
    elif name in ("update_plan", "update_focus"):
        words, code = ("Updating" if is_running else "Updated"), "plan"
    elif name == "ask_user":
        words, code = ("Asking" if is_running else "Asked"), "you a question"
    elif name == "web_search":
        words = "Searching the web for" if is_running else "Searched the web for"
        code = value("query") or "something"
    elif name == "web_fetch":
        words, code = ("Reading" if is_running else "Read"), web_place(value("url")) or "a web page"
    elif name == "helper":
        words = "Using another agent for" if is_running else "Used another agent for"
        code = one_line(value("task"), 80) or "a task"
    else:
        words = "Using" if is_running else "Used"
        code = value("tool") or plain(name).replace("_", " ")

    step = Step(words, code, added=added, removed=removed)
    if status == "error":
        step.is_bad, step.rest, step.added, step.removed = True, ", failed", 0, 0
        if output.startswith("Command timed out"):
            step.rest = ", timed out"
        elif name == "run_command":
            failed = next((n for m in _FAILED.finditer(output) if (n := int(m[1].replace(",", "")))), 0)
            step.rest = f", {failed:,} failed" if failed else ", failed"
    elif status == "rejected":
        cut = next((words for start, words in _CUT.items() if output.startswith(start)), None)
        if cut is None:
            step.words, step.rest = "Denied", ""  # words: draft
            if name == "run_command" and short_command(value("command")):
                step.code = f"`{code}`"
        else:
            done = "finish" if name == "run_command" and cut == ", stopped" else _TO_DO[words]
            step.words, step.rest = f"Didn’t {done}", cut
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
        hook = plain(str(approval.get("hook_name") or "Git hook"), strict=True)  # words: draft
        summary = plain(str(approval.get("hook_summary") or approval.get("summary") or ""), strict=True)
        return Wish(f"Run {hook}?", command=summary)  # words: draft
    path = plain(str(args.get("path") or ""), strict=True)
    if name == "run_command":
        command = approval.get("command") or str(args.get("command") or "")
        warning = "This command can write anywhere on your Mac." if approval.get("sandboxed") is False else ""
        return Wish("Run this command?", command=plain(command.strip(), strict=True), warning=warning)
    if name in ("write_file", "edit_file"):
        diff = approval.get("diff_preview") or ""
        is_new = name == "write_file" and not lines_changed(diff)[1]
        wish = Wish(f"{'Create' if is_new else 'Edit'} {path or 'a file'}?", diff=diff, is_file=True)
    elif name == "web_fetch":
        return Wish("Read this web page?", command=plain(str(args.get("url") or ""), strict=True))
    elif name == "web_search":
        return Wish("Search the web?", command=plain(str(args.get("query") or ""), strict=True))
    else:
        wish = Wish(f"Use {plain(str(args.get('tool') or name), strict=True)}?")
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
    return "~" + path[len(home) :] if path == home or path.startswith(home + "/") else path


def ending_of(session: dict[str, Any]) -> tuple[str, bool]:
    """How the last work ended, and whether that is a good end."""
    run = session.get("last_run") or {}
    # Agents can finish without sending a final plan update.
    if run.get("outcome") == "completed":
        return "Done", True
    steps = session.get("plan_steps") or []
    still_open = sum(s.get("status") in ("pending", "in_progress") for s in steps)
    left = f", {still_open:,} of {count(len(steps), 'step')} left" if still_open else ""
    outcome = run.get("outcome")
    if outcome == "error":
        detail = one_line(run.get("detail") or "", 400).rstrip(".")
        return f"Stopped with an error{': ' + detail if detail else ''}", False
    if outcome == "cut_off":
        return "Answer cut off, too long", False
    if outcome == "turn_limit":
        raw = run.get("detail")
        turns = (
            count(int(raw), "turn")
            if raw is not None and str(raw).isdecimal()
            else f"{raw} turns" if raw else count(25, "turn")
        )
        return f"Reached limit of {turns}{left}", False
    if outcome == "interrupted":
        return f"Cut off when Hypergravity closed on your Mac{left}", False
    if outcome == "stopped":
        return f"Stopped by you{left}", False
    if outcome == "empty":
        return f"Stopped without an answer{left}", False
    return (f"Stopped{left}", False) if left else ("Done", True)


def took(session: dict[str, Any]) -> str:
    run = session.get("last_run") or {}
    start, end = moment(run.get("started_at")), moment(run.get("ended_at"))
    return span((end - start).total_seconds()) if start and end and end > start else ""


# ----------------------------------------------------------------------- files

# The part of `hyg help` about editing files and managing `.env`. 80 characters in a line at most.
# words: draft
HELP_WITH_FILES = """\
Files
  hyg edit FILE        open a file in Hypergravity
  hyg env              list .env names and what is missing
  hyg env set NAME     set a value without showing it, or pipe it in
  hyg env rm NAME      remove a name from .env
  hyg doc info FILE    show document format and size
  hyg doc read FILE [--page N | --rows A:B]  read a page or rows"""

# `hyg doc` usage and validation messages.
# words: draft
DOC_USAGE = "Use hyg doc info FILE or hyg doc read FILE [--page N | --rows A:B]."

# words: draft
DOC_EMPTY_PATH = "Name a file: hyg doc info FILE or hyg doc read FILE."

# words: draft
DOC_PAGE_INVALID = "Use a positive page number, such as --page 1."

# words: draft
DOC_ROWS_INVALID = "Use a 1-based row range, such as --rows 1:50."

# words: draft
DOC_PAGE_AND_ROWS = "Use either --page or --rows, not both."

# words: draft
DOC_PAGE_ON_INFO = "--page and --rows can only be used with hyg doc read."

# words: draft
DOC_PAGE_ONLY_DOCUMENT = "Use --rows A:B for tables instead of --page."

# words: draft
DOC_ROWS_ONLY_TABLE = "Use --page N for documents instead of --rows."

# words: draft
UPDATE_FOR_DOCS = "Update Hypergravity on your Mac for previews."

# words: draft
DOC_SHEET_EMPTY = "This sheet is empty."

# words: draft
DOC_SECRET_REFUSED = "Secret and .env files can’t be read with hyg doc. Use hyg env instead."


# Shown when `hyg doc read` receives a row range past the end of a table.
# words: draft
def doc_no_rows_from(row_start: int) -> str:
    return f"No rows starting at {row_start:,}."


# Shown on stderr when `hyg doc read --rows` exceeds the per-page limit in --json mode.
# words: draft
def doc_rows_capped(limit: int) -> str:
    return f"Showing up to {limit:,} rows per call."

# Someone passed a value on the command line to `hyg env set` or `hyg env NAME=VALUE`.
# words: draft
ENV_VALUE_ON_COMMAND_LINE = (
    "Don’t pass values on the command line, because your shell history keeps them. "
    "Run hyg env set NAME instead, or pipe the value in."
)

# `hyg env` was called with unknown arguments.
# words: draft
ENV_USAGE = "Use hyg env, hyg env set NAME, or hyg env rm NAME."

# `hyg env set` was called without a name.
# words: draft
ENV_SET_USAGE = "Name the key to set: hyg env set NAME."

# `hyg env rm` was called without a name, or with too many arguments.
# words: draft
ENV_RM_USAGE = "Name one key to remove: hyg env rm NAME."

# `hyg env` was called with `-C` or `--folder` without a folder path after it.
# words: draft
ENV_FOLDER_USAGE = "Name a folder after -C or --folder."

# Status line while `hyg env` waits for the project code scan to finish.
# words: draft
ENV_LOOKING = "Scanning project for .env names"

# `hyg env` when a project has no `.env` files and no missing names.
# words: draft
ENV_NONE = "No .env files or missing names in this project."

# Shown under a `.env` file that has no names yet.
# words: draft
ENV_FILE_EMPTY = "No names"

# Shown in place of a hidden value in `hyg env`.
# words: draft
ENV_HIDDEN = "••••••••"

# Shown for a name whose value is empty in `hyg env`.
# words: draft
ENV_EMPTY = "empty"

# Shown beside a `.env` file that is tracked by Git.
# words: draft
ENV_IN_GIT = "tracked by Git"

# Shown beside a `.env` file that cannot be changed.
# words: draft
ENV_READ_ONLY = "read-only"

# Shown beside a name that changes how programs start, such as PATH or NODE_OPTIONS.
# words: draft
ENV_RISKY = "changes how programs start"

# Shown beside a secret whose name exposes it to browsers, such as VITE_SECRET.
# words: draft
ENV_PUBLIC = "exposed to browsers"

# Shown beside a name that appears more than once in the same `.env` file.
# words: draft
ENV_TWICE = "set more than once"

# Shown beside a value that contains invisible characters.
# words: draft
ENV_UNSEEN = "contains invisible characters"


# Shown beside a name whose value differs in the project or in copies.
# words: draft
def env_differs(where: list[str]) -> str:
    if where == ["project"]:
        return "differs in the project"
    return f"differs in {count(len(where), 'copy', 'copies')}"


# Shown under a `.env` file that has lines that could not be parsed.
# words: draft
def env_odd_lines(lines: list[int]) -> str:
    if len(lines) == 1:
        return f"Unreadable line: {lines[0]}"
    shown = ", ".join(map(str, lines[:5]))
    return f"Unreadable lines: {shown}{' …' if len(lines) > 5 else ''}"


# Heading above missing names in `hyg env`.
# words: draft
ENV_MISSING = "Missing"


# Shown beside a missing name that the code reads without a default.
# words: draft
def env_missing_in_code(path: str, line: int) -> str:
    return f"read by {path}:{line}" if line else f"read by {path}"


# Shown beside a missing name that comes from an example file.
# words: draft
def env_missing_in_example(path: str) -> str:
    return f"in {path}"


# Shown beside a missing name that exists in the project when viewing a copy.
# words: draft
ENV_MISSING_IN_PROJECT = "in the project"

# Shown beside a missing name that exists in another session's copy.
# words: draft
ENV_MISSING_IN_COPY = "in another copy"


# Shown beside a missing name when its target file is not `.env`.
# words: draft
def env_for_file(path: str) -> str:
    return f"for {path}"


# Prompt shown by `hyg env set NAME` before reading a value without echoing it.
# words: draft
def env_prompt(name: str) -> str:
    return f"Value for {name} (hidden): "


# `hyg env set NAME` when standard input is neither a terminal nor a pipe or file.
# words: draft
ENV_NEEDS_TERMINAL = "Run hyg env set NAME in a terminal, or pipe the value in."

# `hyg env set NAME` when no value was typed or piped in.
# words: draft
ENV_NOTHING_ENTERED = "No value entered. Nothing was changed."

# `hyg env set NAME` when the value exceeds 64 KB.
# words: draft
ENV_VALUE_TOO_LARGE = "Value is too large. Nothing was changed."

# `hyg env set NAME` when the input is not valid UTF-8 text.
# words: draft
ENV_VALUE_NOT_TEXT = "Value isn’t valid text. Nothing was changed."


# Shown after `hyg env set NAME` writes a value.
# words: draft
def env_saved(name: str, path: str, also_in: int) -> str:
    if also_in:
        return f"Saved {name} in {path}, and in {count(also_in, 'copy', 'copies')}."
    return f"Saved {name} in {path}."


# Shown after `hyg env rm NAME` removes a name.
# words: draft
def env_removed(name: str, path: str, also_in: int) -> str:
    if also_in:
        return f"Removed {name} from {path}, and from {count(also_in, 'copy', 'copies')}."
    return f"Removed {name} from {path}."


# Shown when `hyg env rm NAME` cannot find the name in any `.env` file of the project.
# words: draft
def env_not_found(name: str) -> str:
    return f"{name} isn’t set in this project. Nothing was changed."


# Shown when `hyg edit FILE` cannot find the file.
# words: draft
def edit_not_found(path: str) -> str:
    return f"File not found: {path}{'' if path.endswith('.') else '.'}"  # words: draft


# Shown when `hyg edit FILE` is given a folder instead of a file.
# words: draft
def edit_is_folder(path: str) -> str:
    return f"{path} is a folder. Open it with `hyg open {path}`."  # words: draft


# Shown when `hyg edit FILE` is given something that is neither a file nor a folder.
# words: draft
def edit_not_file(path: str) -> str:
    return f"{path} can’t be opened as a file."


# Shown when `hyg edit -C FOLDER` names a folder that does not exist.
# words: draft
def edit_folder_not_found(path: str) -> str:
    return f"Folder not found: {path}{'' if path.endswith('.') else '.'}"  # words: draft


# Shown when `hyg edit` is given an empty file path.
# words: draft
EDIT_EMPTY_PATH = "Name a file to open: hyg edit FILE."


# ------------------------------------------------------------------ first start

# `choose_worker` when neither a ready agent nor an eligible local model is available.
# words: draft
FIRST_START_NO_WORKER = (
    "No agent or model is ready on this Mac. Run hyg agents to sign in, or hyg get to download a model."
)


# --------------------------------------------------------------------- project

# Continuation lines under `hyg project` in `hyg help`. 80 characters in a line at most.
# words: draft
HELP_WITH_PROJECT = """\
                       --open [FOLDER], init, checkpoints, save [LABEL]
                       restore ID [--file PATH] [--undo]"""

# Usage errors for `hyg project` subcommands and flags.
# words: draft
PROJECT_OPEN_USAGE = "Use hyg project --open [FOLDER] or hyg project --open -C FOLDER."

# words: draft
PROJECT_INIT_USAGE = "Use hyg project init [FOLDER] or hyg project init -C FOLDER."

# words: draft
PROJECT_CHECKPOINTS_USAGE = "Use hyg project checkpoints [FOLDER] or hyg project checkpoints -C FOLDER."

# words: draft
PROJECT_RESTORE_USAGE = "Use hyg project restore ID [--file PATH] [--undo] [-C FOLDER]."

# words: draft
PROJECT_FILE_ONLY_RESTORE = "--file can only be used with hyg project restore."

# words: draft
PROJECT_UNDO_ONLY_RESTORE = "--undo can only be used with hyg project restore."

# words: draft
PROJECT_ALL_USAGE = "--all can only be used with hyg project or hyg project checkpoints."

# words: draft
PROJECT_OPEN_NO_JSON = "--json can’t be used with hyg project --open."

# words: draft
PROJECT_LABEL_TOO_LONG = "Checkpoint name is too long (120 characters max)."

# words: draft
PROJECT_BAD_FILE_PATH = "File paths for restore must be relative to the project."

# words: draft
PROJECT_BAD_FOLDER_PATH = "This folder path can’t be opened in Hypergravity."


# Shown after `hyg project init` creates an empty Git repository.
# words: draft
def project_git_started(name: str) -> str:
    return f"Started Git in {name}. No files were changed or committed."


# Shown by `hyg project checkpoints` when none exist yet.
# words: draft
PROJECT_NO_CHECKPOINTS = "No checkpoints saved yet. Save one with: hyg project save."

# Shown beside a checkpoint saved automatically or before a restore.
# words: draft
PROJECT_CHECKPOINT_KINDS = {
    "by_itself": "automatic",
    "before": "before restore",
}


# Shown after `hyg project save` saves a checkpoint.
# words: draft
def project_checkpoint_saved(title: str) -> str:
    return f"Saved checkpoint: {title}"


# Shown by `hyg project restore` when restoring changes nothing.
# words: draft
PROJECT_CHECKPOINT_NO_CHANGES = "Files already match this checkpoint."

# Shown in `hyg project restore` preview when commits moved since the checkpoint.
# words: draft
PROJECT_BRANCH_MOVED = "Commits stay as they are. Only the selected files change."

# Shown beside each file in `hyg project restore` preview.
# words: draft
PROJECT_RESTORE_FATES = {
    "changed": "changed",
    "created": "restored",
    "removed": "moved aside",
}

# Shown when workspace files change while waiting for restore confirmation.
# words: draft
PROJECT_PREVIEW_CHANGED = "Files changed while waiting. Review the updated preview."

# Confirmation question before `hyg project restore` touches files.
# words: draft
PROJECT_RESTORE_CONFIRM = "Restore these files? Commits stay unchanged."

# Shown after `hyg project restore` completes.
# words: draft
PROJECT_RESTORED = "Files restored. A safety checkpoint was saved first."


# Shown after `hyg project restore` moved new files into quarantine.
# words: draft
def project_moved_aside(number: int, folder: str) -> str:
    what = count(number, "new file")
    return f"Moved {what} to {folder}." if folder else f"Moved {what} aside."


# Shown after `hyg project restore` with the exact scoped undo command.
# words: draft
def project_undo_restore(command: str) -> str:
    return f"Undo with: {command}"


# ----------------------------------------------------------------- session list

# Extra flags shown beneath `hyg ls` in `hyg help`.
# words: draft
HELP_LIST_EXTRA = "--project, --search WORDS, --later, --archived"

# Group headings and row tags in `hyg ls`.
PINNED = "Pinned"  # words: draft
LATER = "Later"  # words: draft
ARCHIVED = "Archived"  # words: draft
UNTIL_NEEDS_YOU = "Until it needs you"  # words: draft


# Wake time label for a session put aside with `hyg later`.
def until_time(time: str) -> str:
    return f"Until {time}"  # words: draft


# Footer hints in `hyg ls` when hidden sessions exist.
def later_hint(number: int) -> str:
    return f"Later, {number:,}: hyg ls --later"  # words: draft


def archived_hint(number: int) -> str:
    return f"Archived, {number:,}: hyg ls --archived"  # words: draft


# Empty-state messages for filtered `hyg ls` views.
NO_ACTIVE_SESSIONS = "No active sessions."  # words: draft
NO_LATER_SESSIONS = "No sessions set aside."  # words: draft
NO_ARCHIVED_SESSIONS = "No archived sessions."  # words: draft
NO_HIDDEN_SESSIONS = "No sessions set aside or archived."  # words: draft
SEARCH_NO_MATCH = "No matching sessions."  # words: draft
SEARCH_INDEXING = "Indexing older messages. More results appear shortly."  # words: draft

# Shown when conflicting flags are passed to `hyg later`.
LATER_FLAG_CONFLICT = "Use either --until or --off, not both."  # words: draft


# Warnings printed to stderr when `/api/sessions/search` reaches its row cap.
def search_capped(limit: int) -> str:
    return f"Showing the first {limit:,} matches. Narrow your search to see more."  # words: draft


def search_filtered_capped(limit: int) -> str:
    return f"Search stopped at the first {limit:,} matches before filtering. Narrow your search."  # words: draft


# ------------------------------------------------------------------- decisions

# Line for `hyg decisions` under Sessions in `hyg help`. 72 characters at most.
# words: draft
HELP_DECISIONS = "hyg decisions          review waiting decisions, --json for scripts"

# Empty queue message in `hyg decisions`.
DECISIONS_EMPTY = "Nothing waiting for you."  # words: draft

# Label above the command, change excerpt, or question text in `hyg decisions`.
DECISIONS_PROOF = "Proof"  # words: draft

# Shown beside any item that cannot be approved directly in the terminal.
DECISION_OPEN_IN_APP = "Open in app"  # words: draft

# Fallback reason when a deferred item carries no `must_read_reason`.
DECISION_MUST_REVIEW = "Open in app to review before allowing."  # words: draft

# Fallback reason for an interrupted `external_once` rule step.
DECISION_RULE_UNCERTAIN = "Check whether this finished before running it again."  # words: draft

# Shown when deciding a held rule step returns 404 on an older Mac app.
DECISION_RULE_UPDATE_MAC = "Update Hypergravity on your Mac to decide rule steps."  # words: draft

# Shown on stderr when `hyg decisions` runs without a terminal and without `--json`.
DECISIONS_NEEDS_TERMINAL = "Run hyg decisions in a terminal to respond, or pass --json."  # words: draft

# Shown when a question answer is empty or not a listed choice.
DECISION_QUESTION_INVALID = "Enter a valid choice and press Return."  # words: draft


# Count and rough time summary printed above the queue in `hyg decisions`.
def decisions_summary(total: int, estimated_seconds: int) -> str:
    label = count(total, "decision")
    if estimated_seconds < 45:
        return f"{label}, under a minute"  # words: draft
    if estimated_seconds < 90:
        return f"{label}, about a minute"  # words: draft
    return f"{label}, about {round(estimated_seconds / 60):,} minutes"  # words: draft


# Footer printed when one or more decisions were left waiting.
def decisions_remaining(number: int) -> str:
    return f"{count(number, 'decision')} still waiting."  # words: draft


# Input prompt hint for a question item in `hyg decisions`.
def decision_question_hint(option_count: int, *, allow_custom: bool, can_later: bool) -> str:
    parts: list[str] = []
    if option_count == 1:
        parts.append("1")
    elif option_count > 1:
        parts.append(f"1 to {option_count}")
    if allow_custom:
        parts.append("your answer")
    if can_later:
        parts.append("l later")
    parts.append("s put aside")
    parts.append("or q quit")
    lead = "Enter " if (option_count or not allow_custom) else "Type "
    return f"{lead}{', '.join(parts)}."  # words: draft


# Confirmations printed after each action in `hyg decisions`.
def decision_allowed(title: str) -> str:
    return f"Allowed “{title}”."  # words: draft


def decision_denied(title: str) -> str:
    return f"Denied “{title}”."  # words: draft


def decision_canceled(title: str) -> str:
    return f"Canceled “{title}”."  # words: draft


def decision_answered(title: str) -> str:
    return f"Answered “{title}”."  # words: draft


def decision_action_sent(action: str, title: str) -> str:
    return f"{action} sent for “{title}”."  # words: draft


def decision_put_aside(title: str) -> str:
    return f"Put aside “{title}” for now."  # words: draft


def decision_later(title: str, until_text: str) -> str:
    return f"Put aside “{title}” {until_text[0].lower()}{until_text[1:]}."  # words: draft


# ----------------------------------------------------------- agreed and review

# Continuation lines in `hyg help` for `hyg agreed` and `hyg review`. 80 characters in a line at most.
# words: draft
HELP_EXT = """\
  hyg agreed           show or edit goal, decisions, and boundaries
                       --goal TEXT, --clear-failed ID, --revision N
                       --decision TEXT, --boundary TEXT (replace whole list)
  hyg review           show test guard findings, read-first places, and notes
                       --run starts a second-agent review"""

# Labels and messages for `hyg agreed`.
AGREED_GOAL = "Goal"  # words: draft
AGREED_NO_GOAL = "No agreed goal yet"  # words: draft
AGREED_DECISIONS = "Decisions"  # words: draft
AGREED_BOUNDARIES = "Boundaries"  # words: draft
AGREED_CHECKS = "Checks"  # words: draft
AGREED_FAILED_TRIES = "Tried and failed"  # words: draft
AGREED_REVISION_NEGATIVE = "Revision must be 0 or greater."  # words: draft
AGREED_REVISION_NEEDS_EDIT = "Use --revision with --goal, --decision, --boundary, or --clear-failed."  # words: draft
AGREED_CLEAR_FAILED_EMPTY = "Name the failed attempt ID to clear: --clear-failed ID."  # words: draft
AGREED_OLD_HELPER = "Hypergravity is older than this version of hyg. Update the app."  # words: draft
AGREED_REPLACE_CONFIRM = "Replace these items?"  # words: draft


# Warning before or after replacing existing decisions or boundaries.
def agreed_replaces(kind: str) -> str:
    return f"Replaces existing {kind}. Dropped:"  # words: draft

# Labels and messages for `hyg review`.
REVIEW_TEST_GUARD = "Test guard"  # words: draft
REVIEW_BLOCKED = "blocked"  # words: draft
REVIEW_WARNING = "warning"  # words: draft
REVIEW_READ_FIRST = "Read first"  # words: draft
REVIEW_NOTES = "Review"  # words: draft
REVIEW_STALE = "out of date after edits"  # words: draft
REVIEW_RUNNING = "Reviewing changes against the goal"  # words: draft
REVIEW_LOST_CONNECTION = "Lost connection to Hypergravity while reviewing."  # words: draft
REVIEW_TIMED_OUT = "Review timed out before finishing."  # words: draft
REVIEW_NONE = "No test guard findings, read-first places, or review notes."  # words: draft
REVIEW_TOUCH_LABELS = {  # words: draft
    "auth": "sign-in",
    "money": "money",
    "key": "keys",
    "database": "database",
    "command": "command",
    "address": "network address",
    "package": "packages",
    "build": "build",
    "agent": "agent",
    "deleted": "deleted",
    "interface": "interface",
}


# Status line while `hyg review --run` waits for a named reviewer.
def review_running(agent: str) -> str:
    return f"Reviewing changes with {agent}"  # words: draft


# -------------------------------------------------------------------- glance

# Line under Sessions in `hyg help`. 80 characters at most.
# words: draft
HELP_LINK = "  hyg link [SESSION]     print a link, --message, --file, --line, --open"

# The part of `hyg help` about agent widgets. 80 characters in a line at most.
# words: draft
HELP_WITH_WIDGETS = """\
Widgets
  hyg widget ls          list saved agent widgets
  hyg widget set SLOT    update a widget (--form metric|progress|list|status)
  hyg widget rm SLOT     remove a saved agent widget"""

# Connected to an older helper without agent widget routes.
UPDATE_FOR_WIDGETS = "Update Hypergravity on your Mac to use agent widgets."  # words: draft

# Usage errors for `hyg widget`.
WIDGET_USAGE = "Use hyg widget ls, hyg widget set SLOT --form ..., or hyg widget rm SLOT."  # words: draft
WIDGET_SET_USAGE = (  # words: draft
    "Name a widget slot and form: "
    "hyg widget set SLOT --form metric|progress|list|status --title TITLE."
)
WIDGET_RM_USAGE = "Name one widget slot to remove: hyg widget rm SLOT."  # words: draft
WIDGET_ITEM_USAGE = "Use --item LABEL=VALUE for list rows."  # words: draft

# Empty state and status labels for `hyg widget ls`.
WIDGET_NONE = "No agent widgets saved."  # words: draft
WIDGET_OUT_OF_DATE = "out of date"  # words: draft


# Shown after `hyg widget rm SLOT`.
def widget_removed(slot: str) -> str:
    return f"Removed widget {slot}."  # words: draft


# Validation errors for `hyg link`.
LINK_FLAG_CONFLICT = "Use either --message or --file, not both."  # words: draft
LINK_LINE_NEEDS_FILE = "Use --line together with --file."  # words: draft
LINK_BAD_MESSAGE = "Message ID isn’t valid."  # words: draft
LINK_BAD_LINE = "Line must be a positive whole number."  # words: draft
LINK_BAD_FILE_PATH = "File path must stay inside the session’s workspace."  # words: draft
LINK_BAD_SESSION_ID = "Session ID isn’t valid."  # words: draft


# ------------------------------------------------------------------ moving in

# Help lines under This Mac in `hyg help`. 80 characters in a line at most.
# words: draft
HELP_WITH_MOVING_IN = """\
  hyg import           list or continue past tool conversations
  hyg keys             show shortcuts, --custom, --check, --json"""

# Shown when an older Hypergravity on this Mac does not have /api/imports.
UPDATE_FOR_IMPORTS = "Update Hypergravity on your Mac to import past conversations."  # words: draft

# Status line while `hyg import --scan` scans local tool histories.
IMPORT_SCANNING = "Scanning Claude Code, Codex, Pi, and T3 Code"  # words: draft

# Empty states and hints for `hyg import`.
IMPORT_NOTHING_SCANNED = "Nothing scanned yet. Hypergravity only looks in other tools when you ask."  # words: draft
IMPORT_SCAN_HINT = "Scan with: hyg import --scan"  # words: draft
IMPORT_NO_MATCH = "No matching conversations."  # words: draft
IMPORT_NONE_FOUND = "No conversations found in scanned tools."  # words: draft

# Resume mode labels shown under each conversation row in `hyg import`.
IMPORT_NATIVE_RESUME = "Native resume"  # words: draft
IMPORT_SUMMARY_RESUME = "Starts with summary and file link"  # words: draft
IMPORT_ALREADY_IN = "Already in Hypergravity"  # words: draft

# Fallback group label when a conversation has no project path.
IMPORT_OTHER_PROJECT = "Other"  # words: draft

# Argument errors for `hyg import`.
IMPORT_FLAG_CONFLICT = "Use --continue by itself, not with --scan or --search."  # words: draft
IMPORT_CONTINUE_USAGE = "Name a conversation ID: hyg import --continue ID."  # words: draft
IMPORT_SEARCH_USAGE = "Enter words to search: hyg import --search WORDS."  # words: draft
IMPORT_FILE_MISSING_CLI = (  # words: draft
    "Original file was removed. Use Hypergravity on your Mac or iPhone to start from a cached summary, if available."
)


# Summary line printed after `hyg import --scan`.
def import_scan_summary(total: int, updated: int, skipped: int) -> str:
    parts = [count(total, "conversation"), f"{updated:,} updated"]
    if skipped:
        parts.append(f"{skipped:,} skipped")
    return ", ".join(parts) + "."  # words: draft


# Footer line when `hyg import` has more matches than one page shows.
def import_more(remaining: int) -> str:
    return f"{remaining:,} more. Narrow with: hyg import --search WORDS"  # words: draft


# Detail line printed after `hyg import --continue ID`.
def import_continued_note(resume_kind: str, folder: str, sid: str, *, already: bool) -> str:
    if already:
        if sid:
            return f"{IMPORT_ALREADY_IN}. Open with hyg go -s {sid}."  # words: draft
        return f"{IMPORT_ALREADY_IN}."  # words: draft
    label = IMPORT_NATIVE_RESUME if resume_kind == "native" else IMPORT_SUMMARY_RESUME
    where = f" in {folder}" if folder else ""
    follow = f". Continue with hyg go -s {sid}." if sid else "."
    return f"{label}{where}{follow}"  # words: draft


# Labels and status notes for `hyg keys`.
KEYS_UNBOUND = "Unbound"  # words: draft
KEYS_CUSTOM_TAG = "custom"  # words: draft
KEYS_NONE = "No shortcuts."  # words: draft
KEYS_BAD_RESPONSE = "Couldn’t read shortcuts response from Hypergravity."  # words: draft
KEYS_NO_CUSTOM = "No custom shortcuts."  # words: draft
KEYS_CHECK_OK = "All shortcuts are valid."  # words: draft
KEYS_LOCAL_OFFLINE = "Hypergravity isn’t running. Reading local keybindings.json."  # words: draft
KEYS_LOCAL_OLD = "Hypergravity is older than this version of hyg. Reading local keybindings.json."  # words: draft
KEYS_LOCAL_UNREACHABLE = "Couldn’t reach Hypergravity. Reading local keybindings.json."  # words: draft


# ----------------------------------------------------------- preview and proof

# Section in `hyg help` for `hyg preview` and `hyg proof`. 72 chars max per line.
# words: draft
HELP_PREVIEW = """\
Preview
  hyg preview [SESSION]  app URL, allowed origins, booted simulators
  hyg proof [SESSION]    proof freshness vs current files, --json"""

# Shown when `hyg preview` or `hyg proof` runs against an older helper.
PREVIEW_UPDATE_MAC = "Update Hypergravity on your Mac to use Preview and Proof."  # words: draft

# Shown by `hyg preview` when no project server port is running.
PREVIEW_EMPTY = "No running app found for this project."  # words: draft

# Section headings and labels for `hyg preview`.
PREVIEW_URL = "URL"  # words: draft
PREVIEW_ORIGINS = "Allowed origins"  # words: draft
PREVIEW_SIMULATORS = "Booted simulators"  # words: draft
PREVIEW_NONE = "None"  # words: draft
PREVIEW_SIM_FREE = "free"  # words: draft
PREVIEW_SIM_IN_USE = "in use"  # words: draft
PREVIEW_SIM_SELECTED = "selected"  # words: draft


# Port list shown beside the preview URL when multiple ports run or URL is external.
def preview_ports(ports: list[int]) -> str:
    label = "port" if len(ports) == 1 else "ports"
    return f"{label} {', '.join(str(port) for port in ports)}"  # words: draft


# Status lines and labels for `hyg proof`.
PROOF_CURRENT = "Proof is current."  # words: draft
PROOF_STALE = "Out of date after edits."  # words: draft
PROOF_UNKNOWN = "Could not confirm proof freshness."  # words: draft
PROOF_MISSING = "No proof captured yet."  # words: draft
PROOF_SIGN_IN_WARN = "Captured while signed in. Keep private."  # words: draft
PROOF_TREE = "Tree"  # words: draft
PROOF_BEFORE_TREE = "Before"  # words: draft
PROOF_CURRENT_TREE = "Current"  # words: draft
PROOF_CAPTURES = {  # words: draft
    "before": "before",
    "after": "after",
    "recording": "recording",
}


# Warning on stderr when `hyg proof` falls back after /changes fails.
def proof_changes_warning(reason: str) -> str:
    return f"Could not check current files: {reason}"  # words: draft


# ----------------------------------------------------------------------- rules

# Section in `hyg help` for `hyg rules`. 80 characters in a line at most.
# words: draft
HELP_WITH_RULES = """\
Rules
  hyg rules              list rules, waiting holds, and suggestions
  hyg rules new TEXT     preview and create a rule from one sentence
  hyg rules show ID      show rule details, file changes, and held steps
  hyg rules on|off ID    turn a rule on or off
  hyg rules run ID       run a rule once now
  hyg rules approve ID [STEP]  review and decide a held or uncertain step
  hyg rules pause|resume stop or restart all rules
  hyg rules history ID   show recent runs, --limit N, --offset N
  hyg rules suggest      list offers, or --accept/--later/--never ID"""

# Shown when an older Hypergravity helper does not expose /api/rules.
RULES_UPDATE_MAC = "Update Hypergravity on your Mac to manage rules."  # words: draft

# Usage and validation errors for `hyg rules`.
RULES_USAGE = (  # words: draft
    "Use hyg rules [list|new|show|on|off|run|approve|pause|resume|history|suggest]."
)
RULES_NEW_USAGE = "Describe the rule: hyg rules new \"Every weekday at 8, ...\"."  # words: draft
RULES_SHOW_USAGE = "Name one rule: hyg rules show ID."  # words: draft
RULES_ON_USAGE = "Name one rule: hyg rules on ID."  # words: draft
RULES_OFF_USAGE = "Name one rule: hyg rules off ID."  # words: draft
RULES_RUN_USAGE = "Name one rule: hyg rules run ID."  # words: draft
RULES_APPROVE_USAGE = "Use hyg rules approve ID [STEP]."  # words: draft
RULES_PAUSE_USAGE = "Use hyg rules pause without extra arguments."  # words: draft
RULES_RESUME_USAGE = "Use hyg rules resume without extra arguments."  # words: draft
RULES_HISTORY_USAGE = "Use hyg rules history ID [--limit N] [--offset N]."  # words: draft
RULES_BAD_ID = "That rule or step ID isn’t valid."  # words: draft
RULES_HISTORY_LIMIT = "Limit must be between 1 and 200."  # words: draft
RULES_HISTORY_OFFSET = "Offset must be 0 or greater."  # words: draft
RULES_HISTORY_ONLY_FLAGS = "--limit and --offset can only be used with hyg rules history."  # words: draft

# Confirmation and terminal notices for `hyg rules`.
RULES_NEEDS_TERMINAL = "Needs confirmation in a terminal."  # words: draft
RULES_NOTHING_CHANGED = "Nothing changed."  # words: draft
RULES_NEW_PROMPT = "Describe the rule in one sentence: "  # words: draft
RULES_NEW_CONFIRM = "Turn on this rule?"  # words: draft
RULES_RESUME_CONFIRM = "Resume all enabled rules?"  # words: draft
RULES_LIMITS_NOTE = (  # words: draft
    "Works in its own copy. Asks before merging, pushing, publishing, "
    "sending, buying, deleting, or changing rules."
)
RULES_WEBHOOK_SECRET_ONCE = (  # words: draft
    "Web message signing secret (shown once; save it now):"
)

# Headings and empty states for `hyg rules`.
RULES_TITLE = "Rules"  # words: draft
RULES_EMPTY = "No rules yet. Create one with hyg rules new \"...\"."  # words: draft
RULES_WAITING = "Waiting for you"  # words: draft
RULES_SUGGESTIONS = "Suggestions"  # words: draft
RULES_ACTIVE = "Active"  # words: draft
RULES_PAUSED = "Paused"  # words: draft
RULES_HISTORY_EMPTY = "No runs yet."  # words: draft
RULES_NO_HELD_STEPS = "No held or uncertain steps waiting for this rule."  # words: draft
RULES_RESUMED_ALL = "Resumed all rules."  # words: draft
RULES_WOULD_HAVE_RUN = "Would have run"  # words: draft
RULES_PART_WHEN = "When"  # words: draft
RULES_PART_WHERE = "Where"  # words: draft
RULES_PART_WHO = "Who"  # words: draft
RULES_PART_MAY_DO = "May do"  # words: draft
RULES_PART_STOP = "Stop when"  # words: draft
RULES_PART_STEPS = "Steps"  # words: draft
RULES_GH_MISSING = "GitHub CLI (gh) isn’t installed."  # words: draft
RULES_GH_SIGNED_OUT = "GitHub CLI (gh) isn’t signed in."  # words: draft
RULES_HOOK_SECRET_SET = "Signing secret saved"  # words: draft
RULES_HOOK_SECRET_MISSING = "No signing secret saved"  # words: draft


def rule_turn_on_confirm(name: str) -> str:
    return f"Turn on “{name}”?"  # words: draft


def rule_run_confirm(name: str) -> str:
    return f"Run “{name}” now?"  # words: draft


def rule_turned_on(name: str) -> str:
    return f"Turned on “{name}”."  # words: draft


def rule_turned_off(name: str) -> str:
    return f"Turned off “{name}”."  # words: draft


def rule_step_not_found(step_run_id: str, rule_id: str) -> str:
    return f"No held step “{step_run_id}” is waiting for “{rule_id}”."  # words: draft


def rule_multiple_held_steps(rule_id: str, step_ids: list[str]) -> str:
    listed = ", ".join(step_ids)
    return f"Multiple steps are waiting for “{rule_id}”. Specify one: {listed}"  # words: draft


def rule_approve_hint(rule_id: str, step_run_id: str) -> str:
    return f"Review with: hyg rules approve {rule_id} {step_run_id}"  # words: draft


def rule_decision_sent(decision: str, rule_id: str) -> str:
    labels = {
        "allow": "Approved step for",
        "deny": "Denied step for",
        "mark_done": "Marked step done for",
        "cancel": "Canceled run for",
    }
    return f"{labels.get(decision, 'Decided step for')} “{rule_id}”."  # words: draft


def rule_question_hint(option_count: int, *, allow_custom: bool) -> str:
    parts: list[str] = []
    if option_count == 1:
        parts.append("1")
    elif option_count > 1:
        parts.append(f"1 to {option_count}")
    if allow_custom:
        parts.append("your answer")
    parts.extend(("n deny", "c cancel", "q quit"))
    lead = "Enter " if (option_count or not allow_custom) else "Type "
    return f"{lead}{', '.join(parts)}."  # words: draft


def rule_timed_out(rule_id: str) -> str:
    return (  # words: draft
        f"Timed out waiting for “{rule_id}”. It may still be running on your Mac. "
        f"Check with hyg rules show {rule_id} before retrying."
    )

# ----------------------------------------------------- terminal, actions, space

# Lines for `hyg help`. 80 characters in a line at most.
# words: draft
HELP_WITH_TERMINAL = """\
Terminal and actions
  hyg terminal         list or open a shell in a session copy, --json
  hyg actions          list project actions, or run NAME
  hyg setup            show copy setup status, --retry to run again
  hyg space            show disk space used by copies, --clear"""

# Shown when an older Mac helper returns 404 for terminal, action, setup, or space routes.
# words: draft
UPDATE_FOR_TERMINAL = "Update Hypergravity on your Mac to use the terminal."

# Shared messages for commands needing a yes or no in a terminal.
# words: draft
NEEDS_CONFIRMATION = "Needs confirmation in a terminal."
# words: draft
NOTHING_CHANGED = "Nothing changed."

# `hyg terminal` messages.
# words: draft
TERMINAL_EMPTY = "No terminals yet."
# words: draft
TERMINAL_PREVIOUS = "Previous output, shell ended"
# words: draft
TERMINAL_END_ASK = "End running shell?"
# words: draft
TERMINAL_NOT_ALLOWED = "Terminal access isn’t enabled for this phone."
# words: draft
TERMINAL_NOT_FOUND = "Terminal not found."
# words: draft
TERMINAL_BAD_ID = "That terminal ID isn’t valid."
# words: draft
TERMINAL_DISCONNECTED = "Lost connection to the terminal."
# words: draft
TERMINAL_USAGE = "Use hyg terminal [--list | --new [--title TEXT] | --id ID | --close ID [--keep-log]]."
# words: draft
TERMINAL_BAD_TITLE = "Enter a terminal title of 200 characters or fewer."
# words: draft
TERMINAL_BAD_FLAG_ID = "Name a terminal ID."


# Shown when no terminal matches the ID given to `hyg terminal`.
# words: draft
def terminal_not_found(named: str) -> str:
    return f"No terminal matches “{named}”. List all with hyg terminal --list."


# Shown after `hyg terminal --close` closes a terminal tab.
# words: draft
def terminal_closed(terminal_id: str) -> str:
    return f"Closed terminal {terminal_id}."


# `hyg actions` messages.
# words: draft
ACTIONS_TITLE = "Actions"
# words: draft
ACTIONS_FROM_T3 = "From t3.json"
# words: draft
ACTIONS_SUGGESTED = "Suggested"
# words: draft
ACTIONS_EMPTY = "No actions configured. Add t3.json or use suggestions."
# words: draft
ACTIONS_USAGE = "Use hyg actions [--json] or hyg actions run NAME [--session ID] [--json]."
# words: draft
ACTIONS_RUN_USAGE = "Name the action to run: hyg actions run NAME."
# words: draft
ACTIONS_TRUST_NOTE = "Runs this exact command in the project folder. Changes to t3.json ask again."
# words: draft
ACTIONS_TRUST_NEEDS_TERMINAL = "Run hyg actions run in a terminal to approve this action."
# words: draft
ACTIONS_CANNOT_TRUST = "This action can’t be approved from this reply. Update Hypergravity and try again."
# words: draft
ACTIONS_NOT_TRUSTED = "not trusted"
# words: draft
ACTIONS_RUNS_ON_CREATE = "runs on new copy"


# Shown when no action matches NAME in `hyg actions run NAME`.
# words: draft
def action_not_found(named: str) -> str:
    return f"No action matches “{named}”. List all with hyg actions."


# Confirmation question before approving and running an untrusted action.
# words: draft
def action_trust_ask(name: str) -> str:
    return f"Allow “{name}” to run on your Mac?"


# Shown after a foreground action exits non-zero.
# words: draft
def action_failed(name: str, exit_code: int | None) -> str:
    if isinstance(exit_code, int) and not isinstance(exit_code, bool):
        return f"{name} exited with code {exit_code}."
    return f"{name} failed."


# `hyg setup` messages.
# words: draft
SETUP_READY = "Copy setup ready"
# words: draft
SETUP_IDLE = "No copy setup has run yet"


# Shown while copy setup is still running.
# words: draft
def setup_running(step: str | None) -> str:
    return f"Setting up copy, running {step}" if step else "Setting up copy"


# Shown when copy setup failed.
# words: draft
def setup_failed(why: str | None) -> str:
    return f"Setup failed: {why}. Copy is ready." if why else "Setup failed. Copy is ready."


# `hyg space` messages.
# words: draft
SPACE_EMPTY = "No extra copies on disk."
# words: draft
SPACE_NOTHING_TO_CLEAR = "No package or build caches to clear."
# words: draft
SPACE_CLEAR_NOTE = "Removes only reinstallable package and build folders. Uncommitted work stays untouched."


# Headline for `hyg space`.
# words: draft
def space_summary(copies: int, size: str) -> str:
    return f"1 copy uses {size}" if copies == 1 else f"{copies:,} copies use {size}"


# Subline for `hyg space`.
# words: draft
def space_clearable(size: str) -> str:
    return f"{size} in package and build folders, work stays safe"


# Confirmation question before `hyg space --clear` removes caches.
# words: draft
def space_clear_ask(size: str, copies: int) -> str:
    return f"Clear {size} from {count(copies, 'copy', 'copies')}?"


# Shown when more cache folders exist beyond the top 10.
# words: draft
def space_and_more(number: int) -> str:
    return f"and {number:,} more"


# Shown after `hyg space --clear` deletes folders.
# words: draft
def space_cleared(size: str, folders: int) -> str:
    return f"Cleared {size} from {count(folders, 'folder')}."

SETUP_REVIEW = "Review setup commands with hyg setup --retry."  # words: draft
ACTIONS_RUNS_ON_SETTLE = "runs when the work reaches main"  # words: draft

# ------------------------------------------------ limits, races, and split work

# Help lines inserted into `hyg help`. 80 characters in a line at most.
# words: draft
HELP_WORKERS_GO = "                       --clean starts fresh with agreed goal"
# words: draft
HELP_WORKERS_LAND = "                       --group [ID] merges a split plan into target"
# words: draft
HELP_WITH_WORKERS = """\
Limits, races, and split work
  hyg workers          show limits, pacing, record, and 7-day usage
                       --project PATH, --days N, --hand-over on|off, --json
  hyg race -a A -a B "prompt"  run the same task on 2 or 3 agents
  hyg race keep ID [SESSION]   keep one race copy as the winner
  hyg race remove-loser ID     remove losing race copies after confirm
  hyg split [SESSION]  draft a split plan, --start [GROUP] to run it"""

# Older helper without Step 5 routes.
UPDATE_FOR_WORKERS = "Update Hypergravity on your Mac for limits, races, and split plans."  # words: draft
GO_CLEAN_OLD_HELPER = "Update Hypergravity on your Mac to use clean hand-over."  # words: draft
GO_CLEAN_AGENT_REQUIRED = "Specify which agent should start clean with -a."  # words: draft
GO_CLEAN_EXTRA_ARGS = "Use hyg go --clean -a AGENT without extra message or model flags."  # words: draft

# Labels and messages for `hyg workers`.
WORKERS_NONE = "No agents found."  # words: draft
WORKERS_NO_RECORD = "No finished sessions yet"  # words: draft
WORKERS_NO_COST = "Does not report cost"  # words: draft
WORKERS_PACING_AHEAD = "Running ahead of pace"  # words: draft
WORKERS_PACING_ROOM = "Room for long work"  # words: draft
WORKERS_PACING_TIGHT = "Usage pace is tight"  # words: draft
WORKERS_AUTO_HANDOVER = "Auto hand-over when limit is reached"  # words: draft
WORKERS_SUGGEST_LOCAL = "Suggest a model on this Mac when a limit is low"  # words: draft
WORKERS_DAYS_INVALID = "Use a whole number of days from 1 to 365."  # words: draft
WORKERS_FLAGS_WITH_HANDOVER = "Use --hand-over by itself, without --project or --days."  # words: draft
WORKERS_AGENT_STATES = {  # words: draft
    "signed_out": "signed out",
    "missing": "not installed",
    "checking": "checking status",
    "too_old": "needs update",
    "error": "not responding",
}


def workers_usage_heading(days: int) -> str:
    return f"Usage, last {count(days, 'day')}"  # words: draft


def workers_no_usage(days: int) -> str:
    return f"No usage recorded in the last {count(days, 'day')}"  # words: draft


def workers_handover_set(enabled: bool) -> str:
    return f"Auto hand-over is now {'on' if enabled else 'off'}."  # words: draft


# Labels and messages for `hyg race`.
RACE_USAGE = (  # words: draft
    'Use hyg race -a AGENT -a AGENT "prompt", hyg race keep ID [SESSION], or hyg race remove-loser ID.'
)
RACE_AGENTS_COUNT = "Choose 2 or 3 agents with -a."  # words: draft
RACE_MODELS_COUNT = "Pass one -m per -a, or omit -m to use each agent’s default."  # words: draft
RACE_PROMPT_REQUIRED = 'Include a prompt: hyg race -a codex -a claude "your task".'  # words: draft
RACE_ID_REQUIRED = "Specify a race ID."  # words: draft
RACE_SELECT_ID = "Multiple races match. Specify one by ID."  # words: draft
RACE_BAD_ID = "Race ID isn’t valid."  # words: draft
RACE_KEEPING = "Keeping"  # words: draft
RACE_REMOVING = "Removing"  # words: draft
RACE_KEEP_USAGE = "Use hyg race keep [RACE] [SESSION]."  # words: draft
RACE_REMOVE_USAGE = "Use hyg race remove-loser [RACE] [SESSION]."  # words: draft
RACE_NEEDS_WINNER = "Choose a winner first with hyg race keep."  # words: draft
RACE_COPY_REMOVED = "Copy removed"  # words: draft
RACE_RECOMMENDED = "recommended"  # words: draft
RACE_KEPT = "kept"  # words: draft
RACE_UNKNOWN_SESSION = "Specify which session to keep."  # words: draft
RACE_NO_SESSION_MATCH = "No copy in this race matches that session or agent."  # words: draft
RACE_MANY_SESSION_MATCH = "Multiple copies in this race match. Specify one by session ID."  # words: draft
RACE_NO_LOSER_MATCH = "No losing copy in this race matches that session or agent."  # words: draft
RACE_ACTION_FLAGS = "Don’t combine -a, -m, --mode, or --effort with keep, remove-loser, or a race ID."  # words: draft


def race_confirm_remove(losing_count: int) -> str:
    if losing_count == 1:
        return "Remove the losing copy and archive its session?"  # words: draft
    return f"Remove {count(losing_count, 'losing copy', 'losing copies')} and archive their sessions?"  # words: draft


# Labels and messages for `hyg split` and `hyg land --group`.
SPLIT_USAGE = "Use hyg split [SESSION] or hyg split --start [GROUP]."  # words: draft
SPLIT_BAD_ID = "Split plan ID isn’t valid."  # words: draft
SPLIT_NO_GROUPS = "No draft split plans found in this folder."  # words: draft
SPLIT_SELECT_GROUP = "Multiple split plans match. Specify one by ID."  # words: draft
SPLIT_ALREADY_STARTED = "This split plan has already started."  # words: draft
SPLIT_START_FLAGS = "Don’t combine --title, --target, or --mode with --start."  # words: draft
SPLIT_PARTS_LABEL = "Parts"  # words: draft
SPLIT_TOUCHES = "touches"  # words: draft
SPLIT_AFTER = "after"  # words: draft
SPLIT_CLASH = "may clash with"  # words: draft
GROUP_LAND_USAGE = "Use hyg land --group [GROUP]."  # words: draft
GROUP_LAND_NO_MESSAGE = "Don’t combine -m with --group."  # words: draft
GROUP_NO_READY = "No split plan is ready to merge in this folder."  # words: draft
GROUP_SELECT_READY = "Multiple split plans are ready. Specify one by ID."  # words: draft


def split_start_confirm(parts: int) -> str:
    return f"Start {count(parts, 'part')} in separate copies?"  # words: draft


def split_start_hint(group_id: str) -> str:
    return f"Start with: hyg split --start {group_id}"  # words: draft


def race_keep_hint(race_id: str) -> str:
    return f"Keep one with: hyg race keep {race_id} SESSION"  # words: draft


def race_remove_hint(race_id: str) -> str:
    return f"Remove the other copy with: hyg race remove-loser {race_id}"  # words: draft


# Usage, confirmations, and status lines for `hyg rules suggest`.
RULES_SUGGEST_USAGE = (  # words: draft
    "Use hyg rules suggest [--accept ID | --later ID | --never ID] [-C FOLDER]."
)
RULES_SUGGEST_CONFLICT = "Use only one of --accept, --later, or --never."  # words: draft
RULES_SUGGEST_ONLY_FLAGS = (  # words: draft
    "--accept, --later, and --never can only be used with hyg rules suggest."
)
RULES_SUGGESTIONS_EMPTY = "No rule suggestions right now."  # words: draft
RULES_SUGGEST_FROM = "From"  # words: draft
RULES_SUGGEST_SNOOZED = "Snoozed suggestion for 14 days."  # words: draft
RULES_SUGGEST_MUTED = "Won’t suggest this rule again for this project."  # words: draft


def rule_suggestion_not_found(suggestion_id: str) -> str:
    return f"Suggestion “{suggestion_id}” wasn’t found."  # words: draft


def rule_suggestion_heading(project_name: str) -> str:
    return f"Suggested rule for {project_name}" if project_name else "Suggested rule"  # words: draft


def rule_suggestion_add_to(target_file: str, sentence_text: str) -> str:
    return f"Add to {target_file}: “{sentence_text}”"  # words: draft


def rule_suggestion_accept_confirm(target_file: str) -> str:
    if target_file and target_file != "rule":
        return f"Add this change to {target_file}?"  # words: draft
    return "Add this suggested rule?"  # words: draft


def rule_suggestion_accepted(target_file: str) -> str:
    return f"Added to {target_file}."  # words: draft


def rule_suggestion_rule_saved(name: str, rule_id: str) -> str:
    return f"Saved rule “{name}” ({rule_id})."  # words: draft


def rule_suggestion_hint(suggestion_id: str) -> str:
    return (  # words: draft
        f"hyg rules suggest --accept {suggestion_id} | "
        f"--later {suggestion_id} | --never {suggestion_id}"
    )


# -------------------------------------------------------------- night and week

# Section in `hyg help` for `hyg night` and `hyg week`. 80 characters in a line at most.
# words: draft
HELP_WITH_NIGHT = """\
Night shift
  hyg night              queue, plan, start, or read tonight’s report
  hyg night add TEXT     queue task (-C, -a, --mode, --source, --ref, --title)
  hyg night rm ID        remove a queued task
  hyg night plan         preview order, agent fits, and do-not-touch list
  hyg night reorder ID   set queued task order (one or more IDs)
  hyg night settings     view or edit --morning, --disk-floor, --only-when-idle
  hyg night start        confirm plan and start the night shift
  hyg night pause|stop   pause or stop the active shift
  hyg night report [ID]  read the morning report, --seen marks it read
  hyg week               last 7 days in main, wait times, checks, spend
                         --days N, -C FOLDER, --items METRIC, --json"""

# Shown when an older Hypergravity helper does not expose /api/night or /api/week.
NIGHT_UPDATE_MAC = "Update Hypergravity on your Mac to use Night shift and Week."  # words: draft

# Usage and validation messages for `hyg night`.
NIGHT_USAGE = (  # words: draft
    "Use hyg night [status|plan|add|rm|reorder|settings|start|pause|stop|report]."
)
NIGHT_ADD_USAGE = "Describe the task: hyg night add \"fix CSV header wrap\"."  # words: draft
NIGHT_RM_USAGE = "Name one task ID to remove: hyg night rm ID."  # words: draft
NIGHT_REORDER_USAGE = "Name queued task IDs in order: hyg night reorder ID [ID...]."  # words: draft
NIGHT_REORDER_DUPLICATE = "Each task ID can appear only once in reorder."  # words: draft
NIGHT_SETTINGS_USAGE = (  # words: draft
    "Use hyg night settings [--morning HOUR] [--disk-floor GB] "
    "[--only-when-idle | --anytime]."
)
NIGHT_IDLE_CONFLICT = "Use either --only-when-idle or --anytime, not both."  # words: draft
NIGHT_MORNING_RANGE = "Morning hour must be between 4 and 11."  # words: draft
NIGHT_FLOOR_RANGE = "Disk floor must be between 1 and 100 GB."  # words: draft
NIGHT_REPORT_USAGE = "Use hyg night report [SHIFT_ID] [--seen]."  # words: draft
NIGHT_BAD_ID = "That task or shift ID isn’t valid."  # words: draft
NIGHT_ADD_ONLY_FLAGS = (  # words: draft
    "-a, --mode, --source, --ref, and --title can only be used with hyg night add."
)
NIGHT_SETTINGS_ONLY_FLAGS = (  # words: draft
    "--morning, --disk-floor, --only-when-idle, and --anytime "
    "can only be used with hyg night settings."
)
NIGHT_SEEN_ONLY_FLAG = "--seen can only be used with hyg night report."  # words: draft
NIGHT_NO_EXTRA_ARGS = "This subcommand takes no extra arguments."  # words: draft

# Confirmations and headings for `hyg night`.
NIGHT_TITLE = "Night shift"  # words: draft
NIGHT_PLAN_HEADING = "Plan before starting"  # words: draft
NIGHT_RESUME_HEADING = "Resuming from last shift"  # words: draft
NIGHT_NEEDS_TERMINAL = "Needs confirmation in a terminal."  # words: draft
NIGHT_NOTHING_CHANGED = "Nothing changed."  # words: draft
NIGHT_LOCAL_AGENT = "This Mac"  # words: draft
NIGHT_UNREAD = "unread"  # words: draft
NIGHT_REPORT_TITLE = "Last night"  # words: draft
NIGHT_REPORT_READY = "Ready"  # words: draft
NIGHT_REPORT_NEEDS_YOU = "Needs you"  # words: draft
NIGHT_REPORT_NOT_DONE = "Not done"  # words: draft
NIGHT_REPORT_COST = "What it cost"  # words: draft
NIGHT_REPORT_MARKED_SEEN = "Marked report as read."  # words: draft
NIGHT_REPORT_NOT_MARKED_SEEN = "Couldn’t mark report as read."  # words: draft
NIGHT_SHIFT_PAUSED = "Paused night shift."  # words: draft
NIGHT_SHIFT_STOPPED = "Stopped night shift."  # words: draft
NIGHT_SHIFT_STOPPING = "Stopping night shift."  # words: draft
NIGHT_SHIFT_FINISHED = "Night shift already finished."  # words: draft
NIGHT_SETTINGS_SAVED = "Saved night shift settings."  # words: draft
NIGHT_NO_NOT_TOUCHED = "Will not touch"  # words: draft


def night_task_added(task_id: str, title: str) -> str:
    return f"Added to tonight: {task_id}  {title}"  # words: draft


def night_task_removed(task_id: str) -> str:
    return f"Removed task {task_id}."  # words: draft


def night_start_confirm(task_count: int, *, resuming: bool = False) -> str:
    verb = "Resume" if resuming else "Start"
    return f"{verb} night shift with {count(task_count, 'task')}? Never merges or pushes."  # words: draft


def night_started(task_count: int) -> str:
    return f"Started night shift with {count(task_count, 'task')}. Never merges or pushes."  # words: draft


def night_cost_line(label: str, tasks: int, cost_text: str) -> str:
    return f"{label}, {count(tasks, 'task')}, {cost_text}"  # words: draft


def night_total_time(duration: str) -> str:
    return f"Total time {duration}"  # words: draft


def _floor_gigabytes(value: float) -> str:
    if value >= 99.95:
        if abs(value - round(value)) < 1e-9:
            return f"{value:,.0f}"
        return f"{value:,.6f}".rstrip("0").rstrip(".")
    one_decimal = f"{value:.1f}"
    if abs(value - float(one_decimal)) < 1e-9:
        return one_decimal
    # Keep extra precision so non-tenth floors like 4.96 or 4.91 never round onto free_gb.
    return f"{value:.6f}".rstrip("0").rstrip(".")


def night_settings_line(
    morning_label: str | None,
    disk_floor_gb: float | None,
    only_when_idle: bool | None,
) -> str:
    parts: list[str] = []
    if morning_label:
        parts.append(f"morning target {morning_label}")
    if disk_floor_gb is not None:
        parts.append(f"disk floor {_floor_gigabytes(disk_floor_gb)} GB")
    if only_when_idle is not None:
        parts.append("only when idle" if only_when_idle else "runs anytime (1 while in use)")
    if not parts:
        return ""
    line = ", ".join(parts)
    return f"{line[0].upper()}{line[1:]}"  # words: draft


def night_plan_summary(fits: int, waits: int, morning_label: str) -> str:
    return f"{fits:,} fit, {waits:,} wait, morning target {morning_label}"  # words: draft


def night_will_not_touch(items: list[str]) -> str:
    return f"{NIGHT_NO_NOT_TOUCHED}: {', '.join(items)}."  # words: draft


# Usage and labels for `hyg week`.
WEEK_USAGE = "Use hyg week [--days N] [-C FOLDER] [--items METRIC [--limit N] [--offset N]]."  # words: draft
WEEK_DAYS_RANGE = "Days must be between 1 and 365."  # words: draft
WEEK_LIMIT_RANGE = "Limit must be between 1 and 200."  # words: draft
WEEK_OFFSET_RANGE = "Offset must be 0 or greater."  # words: draft
WEEK_ITEMS_ONLY_FLAGS = "--limit and --offset can only be used with --items."  # words: draft
WEEK_METRIC_EMPTY = "Name a metric after --items."  # words: draft
WEEK_NONE = "None"  # words: draft
WEEK_ITEMS_EMPTY = "No matching sessions."  # words: draft
WEEK_DELETED = "deleted"  # words: draft


def week_title(days: int, project_name: str | None) -> str:
    scope = f", {project_name}" if project_name else ""
    return f"Last {count(days, 'day')}{scope}"  # words: draft


def week_items_more(shown: int, total: int, next_offset: int) -> str:
    return f"Showing {shown:,} of {total:,}. Next page: --offset {next_offset:,}"  # words: draft
