"""Finds out what the lines about a session's work need to know: what a step does, how a run ended,
what a command would delete, when a limit starts over. The texts themselves are in words.py."""

from __future__ import annotations

import glob
import os
import re
import shlex
import time
import unicodedata
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from . import words
from . import i18n
from .hyg.words import folder_of, given, lines_changed, plain, short_command, short_path, web_place
from .models import ApprovalRequest, GuardKind, LastRun, PlanStep, SessionSummary, ToolCallItem
from .preview.browser_tools import SIGN_IN_GATED_TOOL_NAMES, detect_risky_action, origin_of_url

LONGEST = 60


def line_of(text: str, longest: int = LONGEST) -> str:
    """One line that fits. What is code still ends as code."""
    line = " ".join(plain(text).split())
    line = line if line.endswith("..") else line.removesuffix(".")
    if len(line) <= longest:
        return text if line == text else line
    if line[: longest - 1].count("`") % 2:
        return line[: longest - 2].rstrip() + "…`"
    cut = line[: longest - 1]
    at = cut.rfind(" ")
    return (cut[:at] if at > longest // 2 else cut).rstrip(" ,;:.") + "…"


def question_of(text: str, *, truncate: bool = True) -> str:
    """The question itself, without what is explained around it."""
    lines = [line for line in text.splitlines() if line.strip()] or [text]
    picked = next((line for line in lines if line.rstrip().endswith("?")), lines[0])
    return line_of(picked) if truncate else picked


def _first_line(command: str) -> str:
    line = next((part.strip() for part in plain(command).splitlines() if part.strip()), "")
    if match := re.match(r"cd [^;|&`$()<>]*&& (.+)", line):
        return match[1]
    return line


def folder_name(session: SessionSummary) -> str:
    return folder_of({"copy_of": session.copy_of, "workspace_path": session.workspace_path})


def project_name(session: SessionSummary) -> str:
    """For a line that says it only where there is one. A folder for questions is called after an ID."""
    place = Path(session.workspace_path)
    has_none = session.without_project or place.parent.name == "Questions" and re.fullmatch(r"[0-9a-f-]{36}", place.name)
    return "" if has_none else folder_name(session)


def moment(stamp: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone() if stamp else None
    except ValueError:
        return None


def clock(stamp: str | None, now: datetime | None = None, *, past: bool = False) -> str | None:
    """The time, with the day when that is not today."""
    at = moment(stamp)
    if at is None:
        return None
    today = (now or datetime.now().astimezone()).date()
    if past:
        days = (today - at.date()).days
        if days <= 0:
            day = None
        elif days == 1:
            day = words.YESTERDAY
        elif days < 7:
            day = i18n.date(at, True)
        else:
            day = i18n.date(at, False)
    else:
        days = (at.date() - today).days
        day = i18n.date(at, True) if days < 7 else i18n.date(at, False)
        day = None if days <= 0 else words.TOMORROW if days == 1 else day
    return words.at_a_time(i18n.clock(at), day)


# What it does


def step_of_plan(steps: list[PlanStep]) -> str | None:
    if len(steps) < 2 or not any(step.status in ("pending", "in_progress") for step in steps):
        return None
    current = next((n for n, step in enumerate(steps) if step.status == "in_progress"), None)
    if current is None:
        current = next(n for n, step in enumerate(steps) if step.status == "pending")
    return words.step_of_plan(current + 1, len(steps))


_IS_TOOL = re.compile(r"[a-z]+(_[a-z]+)+|helper")


def doing(
    state: str,
    detail: str | None,
    step: ToolCallItem | None,
    plan: str | None,
    *,
    scrub: Callable[[str], str] | None = None,
) -> str:
    """What it does at this moment."""
    told = (detail or "").strip().removesuffix("...")
    first, _, rest = told.partition(" ")
    if state == "running_tool" and step is not None:
        line = _step(step, truncate=scrub is None)
    elif first == "Running" and _IS_TOOL.fullmatch(rest):
        # Before anything else is known about the step.
        line = _step(ToolCallItem(id="", name=rest, arguments_json="{}"))
    else:
        line = words.WRITES_ANSWER if told == "Writing" else told
    line = line or words.WORKS
    if scrub is not None:
        line = scrub(line)
    if not plan:
        return line_of(line)
    return words.with_step(line_of(line, LONGEST - len(words.with_step("", plan))), plan)


def _step(tool: ToolCallItem, *, truncate: bool = True) -> str:
    args = given(tool.arguments_json)

    def value(key: str) -> str | None:
        found = args.get(key)
        return " ".join(plain(found).split()) or None if isinstance(found, str) else None

    file = Path(value("path") or "").name or None
    match tool.name:
        case "run_command":
            command = value("command") or ""
            return words.runs((short_command if truncate else _first_line)(command) or None)
        case "write_file" | "write_document":
            return words.writes(file)
        case "edit_file":
            return words.changes(file)
        case "read_file":
            return words.reads(file)
        case "read_document":
            page = args.get("page_start")
            if args.get("ocr") is True and isinstance(page, int) and not isinstance(page, bool) and page >= 1:
                return words.running_ocr(page, file)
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
        case "describe_tool":
            return words.checks_tool(value("tool") or value("query"))
        case "call_tool":
            return words.uses_on(value("tool"), value("server"))
        case "use_skill":
            return words.loads_skill(value("name") or value("query"))
        case "browser_look":
            return words.LOOKS_AT_PREVIEW
        case "browser_console":
            return words.CHECKS_CONSOLE
        case "browser_network":
            return words.CHECKS_NETWORK
        case "browser_click":
            return words.CLICKS_IN_PREVIEW
        case "browser_type":
            return words.TYPES_IN_PREVIEW
        case "browser_screenshot":
            return words.TAKES_SCREENSHOT
        case "simulator_look":
            return words.LOOKS_AT_SIMULATOR
        case "simulator_tap":
            return words.TAPS_SIMULATOR
        case "simulator_type":
            return words.TYPES_IN_SIMULATOR
        case "simulator_screenshot":
            return words.TAKES_SCREENSHOT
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
    # Keep the underlying reason after program_failed()'s opening sentence.
    if run.detail_copy:
        values = run.detail_copy.get("values") or {}
        if run.detail_copy.get("key", "").split(".")[0] == "program_failed":
            detail = values.get("cleaned") or values.get("_trim_words") or detail
        else:
            detail = i18n.render(run.detail_copy, detail)
    elif ". It said: " in detail:  # Earlier helpers kept only the sentence.
        _, _, said = detail.partition(". It said: ")
        if said:
            detail = said
    sentence = re.split(r"(?:(?<!\.\.\.)|(?<=\.\.\.\.))(?<=[.!?])\s", detail, maxsplit=1)[0]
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


class Guard(BaseModel):
    """A stop triggered outside the model, kept on the session's work record."""

    kind: GuardKind
    count: int = 0
    at: str
    file: str | None = None
    saved: bool = True
    # False when detected after the fact (for example Auto mode or shell redirection).
    before: bool = True
    # Extra facts for rendering the line on stall and disk_low stops.
    seconds: int | None = None
    free_gb: float | None = None
    drop_gb: float | None = None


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
_TURNS_AROUND = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
_SAFE_BIN_DIRS = frozenset({
    "/bin",
    "/usr/bin",
    "/usr/local/bin",
    "/opt/homebrew/bin",
})
_SAFE_NPM_SCRIPTS = frozenset({"test", "lint", "typecheck", "check", "build", "verify", "format:check"})
_SAFE_NPM_SCRIPT_PREFIXES = ("test:", "lint:", "typecheck:", "check:", "build:")
_ENV_VALUE_FLAGS = frozenset({"-u", "-C"})
_SUDO_VALUE_FLAGS = frozenset({"-u", "-g", "-C", "-D", "-h", "-p", "-r", "-t", "-U"})
_XARGS_VALUE_FLAGS = frozenset({"-I", "-n", "-P", "-L", "-d", "-s", "-E", "-J", "-a"})
_CURL_VALUE_FLAGS = frozenset({
    "-H", "--header", "-X", "--request", "-d", "--data", "--data-raw", "--data-binary", "--data-urlencode",
    "-u", "--user", "-o", "--output", "-F", "--form", "-T", "--upload-file", "-b", "--cookie", "-c",
    "-A", "--user-agent", "-e", "--referer", "-m", "--max-time", "--connect-timeout", "-w", "-x", "--proxy",
})
_CURL_SHORT_VALUE_CHARS = frozenset("HXduXoFTbcAemwxKErD")
_WGET_VALUE_FLAGS = frozenset({"-O", "--output-document", "-P", "--directory-prefix", "--header", "--post-data", "--post-file"})
_WGET_SHORT_VALUE_CHARS = frozenset("OPlUtTQ")
_SSH_VALUE_FLAGS = frozenset({"-p", "-i", "-l", "-o", "-F", "-J", "-L", "-R", "-D", "-W", "-b", "-c", "-E", "-I", "-m", "-O", "-Q", "-S"})

_PYTEST_LONG = frozenset({
    "--quiet", "--verbose", "--no-header", "--tb=short", "--tb=long", "--tb=line", "--tb=no", "--tb=auto",
    "--collect-only", "--lf", "--last-failed", "--ff", "--failed-first", "--exitfirst", "--showlocals",
    "--strict-markers", "--color=yes", "--color=no", "--color=auto", "--no-cov",
})
_RUFF_CHECK_LONG = frozenset({
    "--quiet", "--verbose", "--diff", "--statistics", "--show-source", "--no-cache",
    "--output-format=text", "--output-format=concise", "--output-format=full", "--output-format=json",
})
_RUFF_FORMAT_LONG = frozenset({"--check", "--diff", "--quiet", "--verbose", "--no-cache"})
_ESLINT_LONG = frozenset({"--quiet", "--color", "--no-color", "--no-eslintrc", "--no-ignore", "--stats"})
_TSC_LONG = frozenset({
    "--noEmit", "--pretty", "--strict", "--listFiles", "--listFilesOnly", "--skipLibCheck", "--noEmitOnError",
})
_LS_LONG = frozenset({
    "--all", "--almost-all", "--human-readable", "--classify", "--reverse", "--recursive",
    "--color=auto", "--color=always", "--color=never",
})
_CAT_LONG = frozenset({"--number", "--number-nonblank", "--squeeze-blank", "--show-ends", "--show-tabs"})
_RG_LONG = frozenset({
    "--line-number", "--no-heading", "--with-filename", "--no-filename", "--ignore-case", "--smart-case",
    "--case-sensitive", "--fixed-strings", "--word-regexp", "--files", "--files-with-matches",
    "--files-without-match", "--count", "--hidden", "--no-ignore", "--multiline", "--stats", "--only-matching",
})
_RG_VALUE_LONG = frozenset({"--glob", "--type", "--type-not", "--max-count", "--context", "--before-context", "--after-context"})
_GIT_STATUS_LONG = frozenset({
    "--short", "--branch", "--porcelain", "--long", "--verbose", "--untracked-files",
    "--untracked-files=all", "--untracked-files=normal", "--untracked-files=no", "--ignored", "--no-ahead-behind",
})
_GIT_DIFF_LONG = frozenset({
    "--stat", "--numstat", "--shortstat", "--summary", "--name-only", "--name-status", "--cached", "--staged",
    "--no-ext-diff", "--no-textconv", "--color", "--no-color", "--check", "--ignore-all-space", "--ignore-space-change",
})
_GIT_LOG_LONG = frozenset({
    "--oneline", "--stat", "--numstat", "--shortstat", "--name-only", "--name-status", "--graph", "--decorate",
    "--all", "--no-merges", "--merges", "--first-parent", "--reverse", "--no-ext-diff", "--no-textconv",
})
_NPM_LONG = frozenset({"--silent", "--verbose", "--if-present", "--no-color", "--color"})
_SWIFT_LONG = frozenset({"--parallel", "--no-parallel", "--verbose", "--quiet", "--enable-test-discovery", "--list-tests"})
_CARGO_LONG = frozenset({
    "--quiet", "--verbose", "--all-targets", "--all-features", "--no-default-features", "--workspace", "--lib",
    "--bins", "--tests", "--doc", "--no-run", "--no-fail-fast", "--release", "--locked", "--offline", "--frozen",
    "--message-format=short", "--message-format=human", "--message-format=json",
})
_GO_TEST_FLAGS = frozenset({"-v", "-race", "-short", "-failfast", "-json", "-cover"})
_GO_TEST_VALUE_FLAGS = frozenset({"-count", "-run", "-skip", "-timeout", "-shuffle"})
_MAKE_TEST_LONG = frozenset({"--dry-run", "--silent", "--keep-going", "--no-print-directory"})
_XCODEBUILD_FLAGS = frozenset({"-quiet", "-verbose"})
_XCODEBUILD_VALUE_FLAGS = frozenset({
    "-workspace", "-project", "-scheme", "-destination", "-only-testing", "-skip-testing",
    "-enableCodeCoverage", "-parallel-testing-enabled",
})


def _is_plain_single_line(text: str, limit: int = 80) -> bool:
    if not text or len(text) > limit:
        return False
    if any(ch in text for ch in ("\t", "\r", "\n")):
        return False
    for ch in text:
        if ch in _TURNS_AROUND or unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp", "Co", "Cn"):
            return False
    return plain(text, strict=True) == text


def _command_text(approval: ApprovalRequest) -> str:
    args = given(approval.arguments_json)
    return approval.command if approval.command is not None else str(args.get("command") or "")


def _clean_arg(value: object, *, strict: bool = False) -> str | None:
    return " ".join(plain(value, strict=strict).split()) or None if isinstance(value, str) else None


def stake_of(
    approval: ApprovalRequest,
    folder: str,
    *,
    truncate: bool = True,
    tainted_by: Sequence[str] = (),
    sign_in_active: bool = False,
) -> str:
    """What a yes would do, as far as that can be known. It looks at the files, so not in the main loop."""
    args = given(approval.arguments_json)
    path = str(args.get("path") or "")
    match approval.tool_name:
        case "run_command":
            command = _command_text(approval)
            raw = _command_at_stake(command, folder, truncate=truncate) or words.wants_to_run(
                (short_command if truncate else _first_line)(command)
            )
        case "write_file" | "edit_file":
            is_new = approval.tool_name == "write_file" and not lines_changed(approval.diff_preview)[1]
            # Where it is matters as soon as it is not in the session's own folder.
            place = (Path(path).name if _is_inside(path, folder) else short_path(path)) or None
            raw = words.wants_to_write(place) if is_new else words.wants_to_change(place)
        case "write_document":
            inside = bool(folder and path and _is_inside(path, folder))
            is_new = not os.path.exists(os.path.join(folder, path)) if inside else True
            place = (Path(path).name if inside else short_path(path)) or None
            raw = words.wants_to_write(place) if is_new else words.wants_to_change(place)
        case "web_fetch":
            raw = words.wants_to_open(web_place(str(args.get("url") or "")) or None)
        case "web_search":
            raw = words.wants_to_search_web(str(args.get("query") or "") or None)
        case "call_tool":
            raw = words.wants_to_run_tool(
                _clean_arg(args.get("tool"), strict=True),
                _clean_arg(args.get("server"), strict=True),
            )
        case "describe_tool":
            raw = words.wants_to_check_tool(
                _clean_arg(args.get("tool"), strict=True) or _clean_arg(args.get("query"), strict=True)
            )
        case "use_skill":
            raw = words.wants_to_load_skill(
                _clean_arg(args.get("name"), strict=True) or _clean_arg(args.get("query"), strict=True)
            )
        case (
            "browser_look"
            | "browser_console"
            | "browser_network"
            | "browser_click"
            | "browser_type"
            | "browser_screenshot"
        ):
            raw_origin = args.get("origin") or args.get("url")
            origin = origin_of_url(raw_origin) if isinstance(raw_origin, str) and raw_origin else None
            target_info = args.get("target_info") if isinstance(args.get("target_info"), dict) else None
            risky = detect_risky_action(approval.tool_name, args, target_info=target_info)
            if risky is None and isinstance(args.get("risky_action"), str) and args["risky_action"].strip():
                risky = args["risky_action"].strip().lower()
            if risky is not None:
                raw = words.wants_to_submit(risky, origin)
            elif approval.tool_name in SIGN_IN_GATED_TOOL_NAMES and sign_in_active:
                raw = words.signed_in_look(origin)
            elif approval.tool_name == "browser_click":
                raw = words.wants_to_submit("click", origin)
            elif approval.tool_name == "browser_type":
                raw = words.wants_to_submit("type", origin)
            elif origin:
                raw = words.wants_to_open_site(origin)
            else:
                raw = words.wants_to_use(approval.tool_name.replace("_", " "))
        case "simulator_look" | "simulator_tap" | "simulator_type" | "simulator_screenshot":
            target_info = args.get("target_info") if isinstance(args.get("target_info"), dict) else None
            risky = detect_risky_action(approval.tool_name, args, target_info=target_info)
            if risky is None and isinstance(args.get("risky_action"), str) and args["risky_action"].strip():
                risky = args["risky_action"].strip().lower()
            if risky is not None:
                raw = words.wants_to_submit(risky)
            elif approval.tool_name == "simulator_tap":
                raw = words.wants_to_submit("tap in simulator")
            elif approval.tool_name == "simulator_type":
                raw = words.wants_to_submit("type in simulator")
            else:
                raw = words.wants_to_use(approval.tool_name.replace("_", " "))
        case _:
            raw = words.wants_to_use(str(args.get("tool") or approval.tool_name.replace("_", " ")))
    source = next((item.strip() for item in tainted_by if item and item.strip()), "")
    if source:
        raw = words.after_reading(plain(source, strict=True), raw)
    return line_of(raw) if truncate else raw


def _is_inside(path: str, folder: str) -> bool:
    whole = os.path.realpath(os.path.join(folder, path))
    return whole.startswith(os.path.realpath(folder) + os.sep)


def _safe_executable(token: str) -> str | None:
    if "/" not in token:
        return token
    if ".." in token.split("/"):
        return None
    if os.path.dirname(token) not in _SAFE_BIN_DIRS:
        return None
    return os.path.basename(token) or None


def _short_cluster_ok(
    token: str, allowed: frozenset[str], value_chars: frozenset[str] = frozenset()
) -> tuple[bool, bool]:
    """Return `(valid, needs_next_arg)` for a single-dash short-flag cluster."""
    if len(token) < 2:
        return False, False
    for pos, ch in enumerate(token[1:], start=1):
        if ch in value_chars:
            return True, pos == len(token) - 1
        if ch not in allowed:
            return False, False
    return True, False


def _flags_allowed(
    args: list[str],
    *,
    long_flags: frozenset[str] = frozenset(),
    long_value_flags: frozenset[str] = frozenset(),
    long_digit_flags: frozenset[str] = frozenset(),
    short_flags: frozenset[str] = frozenset(),
    short_value_flags: frozenset[str] = frozenset(),
    short_digit_flags: frozenset[str] = frozenset(),
    allow_dash_digits: bool = False,
) -> bool:
    idx = 0
    while idx < len(args):
        tok = args[idx]
        if not tok.startswith("-"):
            idx += 1
            continue
        if tok == "-" or tok == "--":
            return False
        if tok.startswith("--"):
            if tok in long_flags:
                idx += 1
                continue
            if tok in long_value_flags:
                if idx + 1 >= len(args) or args[idx + 1].startswith("-"):
                    return False
                idx += 2
                continue
            if tok in long_digit_flags:
                if idx + 1 >= len(args) or not args[idx + 1].isdigit():
                    return False
                idx += 2
                continue
            name, sep, value = tok.partition("=")
            if sep and name in long_value_flags and value:
                idx += 1
                continue
            if sep and name in long_digit_flags and value.isdigit():
                idx += 1
                continue
            return False
        if allow_dash_digits and tok[1:].isdigit():
            idx += 1
            continue
        if len(tok) == 2 and tok[1] in short_digit_flags:
            if idx + 1 >= len(args) or not args[idx + 1].isdigit():
                return False
            idx += 2
            continue
        if len(tok) > 2 and tok[1] in short_digit_flags and tok[2:].isdigit():
            idx += 1
            continue
        ok, needs_next = _short_cluster_ok(tok, short_flags, short_value_flags)
        if not ok:
            return False
        if needs_next:
            if idx + 1 >= len(args) or args[idx + 1].startswith("-"):
                return False
            idx += 2
        else:
            idx += 1
    return True


def _is_safe_segment(part: list[str]) -> bool:
    base = _safe_executable(part[0])
    if base is None:
        return False
    args = part[1:]
    match base:
        case "pytest":
            return _flags_allowed(
                args,
                long_flags=_PYTEST_LONG,
                long_digit_flags=frozenset({"--maxfail", "--durations"}),
                short_flags=frozenset("qvxsl"),
                short_value_flags=frozenset("km"),
            )
        case "ruff":
            if args[:1] == ["check"]:
                return _flags_allowed(
                    args[1:],
                    long_flags=_RUFF_CHECK_LONG,
                    long_value_flags=frozenset({"--select", "--ignore"}),
                    short_flags=frozenset("qvs"),
                )
            if args[:1] == ["format"] and "--check" in args[1:]:
                return _flags_allowed(
                    args[1:], long_flags=_RUFF_FORMAT_LONG, short_flags=frozenset("qv")
                )
            return False
        case "eslint":
            return _flags_allowed(
                args,
                long_flags=_ESLINT_LONG,
                long_digit_flags=frozenset({"--max-warnings"}),
                short_flags=frozenset("q"),
            )
        case "tsc":
            return "--noEmit" in args and _flags_allowed(args, long_flags=_TSC_LONG)
        case "ls":
            return _flags_allowed(args, long_flags=_LS_LONG, short_flags=frozenset("laAhFrtSR1d"))
        case "cat":
            return _flags_allowed(args, long_flags=_CAT_LONG, short_flags=frozenset("nbsetETv"))
        case "rg":
            return _flags_allowed(
                args,
                long_flags=_RG_LONG,
                long_value_flags=_RG_VALUE_LONG,
                short_flags=frozenset("nHhiSFwlLcuov"),
                short_value_flags=frozenset("gtTmABC"),
            )
        case "git":
            if args[:1] == ["status"]:
                return _flags_allowed(args[1:], long_flags=_GIT_STATUS_LONG, short_flags=frozenset("sbv"))
            if args[:1] == ["diff"]:
                return _flags_allowed(args[1:], long_flags=_GIT_DIFF_LONG, short_flags=frozenset("wbu"))
            if args[:1] == ["log"]:
                return _flags_allowed(
                    args[1:],
                    long_flags=_GIT_LOG_LONG,
                    long_digit_flags=frozenset({"--max-count"}),
                    short_digit_flags=frozenset("n"),
                    allow_dash_digits=True,
                )
            return False
        case "npm" | "pnpm" | "yarn":
            if args[:1] == ["test"]:
                return _flags_allowed(args[1:], long_flags=_NPM_LONG, short_flags=frozenset("s"))
            if base == "npm" and args[:1] == ["run"]:
                script: str | None = None
                for tok in args[1:]:
                    if tok.startswith("-"):
                        if tok in _NPM_LONG:
                            continue
                        ok, needs_next = _short_cluster_ok(tok, frozenset("s"))
                        if not ok or needs_next:
                            return False
                        continue
                    if script is not None:
                        return False
                    if tok not in _SAFE_NPM_SCRIPTS and not tok.startswith(_SAFE_NPM_SCRIPT_PREFIXES):
                        return False
                    script = tok
                return script is not None
            return False
        case "swift":
            if args[:1] not in (["test"], ["build"]):
                return False
            idx = 1
            while idx < len(args):
                tok = args[idx]
                if tok in _SWIFT_LONG:
                    idx += 1
                elif tok in ("--filter", "--skip"):
                    if idx + 1 >= len(args) or args[idx + 1].startswith("-"):
                        return False
                    idx += 2
                elif tok == "--configuration":
                    if idx + 1 >= len(args) or args[idx + 1] not in ("debug", "release"):
                        return False
                    idx += 2
                elif tok in ("--configuration=debug", "--configuration=release"):
                    idx += 1
                elif tok.startswith(("--filter=", "--skip=")) and tok.split("=", 1)[1]:
                    idx += 1
                elif tok.startswith("-"):
                    ok, needs_next = _short_cluster_ok(tok, frozenset("qv"))
                    if not ok or needs_next:
                        return False
                    idx += 1
                else:
                    return False
            return True
        case "cargo":
            return args[:1] in (["test"], ["check"]) and _flags_allowed(
                args[1:], long_flags=_CARGO_LONG, short_flags=frozenset("qv")
            )
        case "go":
            if args[:1] != ["test"]:
                return False
            idx = 1
            while idx < len(args):
                tok = args[idx]
                if not tok.startswith("-"):
                    idx += 1
                    continue
                if tok in _GO_TEST_FLAGS:
                    idx += 1
                    continue
                if tok in _GO_TEST_VALUE_FLAGS:
                    if idx + 1 >= len(args) or args[idx + 1].startswith("-"):
                        return False
                    idx += 2
                    continue
                name, sep, value = tok.partition("=")
                if sep and name in _GO_TEST_VALUE_FLAGS and value:
                    idx += 1
                    continue
                return False
            return True
        case "make":
            if args[:1] != ["test"]:
                return False
            for tok in args[1:]:
                if tok in _MAKE_TEST_LONG:
                    continue
                if tok.startswith("-") and not tok.startswith("--"):
                    ok, needs_next = _short_cluster_ok(tok, frozenset("nsk"))
                    if ok and not needs_next:
                        continue
                return False
            return True
        case "xcodebuild":
            if args[:1] != ["test"] or any("=" in tok for tok in args[1:]):
                return False
            idx = 1
            while idx < len(args):
                tok = args[idx]
                if tok in _XCODEBUILD_FLAGS:
                    idx += 1
                elif tok in _XCODEBUILD_VALUE_FLAGS:
                    if idx + 1 >= len(args) or args[idx + 1].startswith("-"):
                        return False
                    idx += 2
                else:
                    return False
            return True
    return False


def _write_document_at_stake(approval: ApprovalRequest, folder: str) -> bool:
    from .docs.create import SUPPORTED_KINDS, has_risky_spreadsheet_formula
    from .docs.ooxml_safe import OOXMLSafeError
    from .tools import starts_programs

    args = given(approval.arguments_json)
    if not args:
        return True
    path = str(args.get("path") or "")
    if not folder or starts_programs(path, folder):
        return True
    kind = str(args.get("kind") or "").strip().lower().lstrip(".")
    if kind not in SUPPORTED_KINDS:
        return True
    if kind == "xlsx":
        try:
            return has_risky_spreadsheet_formula(args["spec"])
        except (KeyError, TypeError, ValueError, OOXMLSafeError):
            return True
    return False


def is_at_stake(approval: ApprovalRequest, folder: str = "") -> bool:
    """True unless the approval is a short, sandboxed, allowlisted single-line command."""
    if approval.tool_name == "write_document":
        return _write_document_at_stake(approval, folder)
    if approval.tool_name != "run_command" or approval.sandboxed is not True:
        return True
    return approval.serious or command_at_stake(_command_text(approval), folder)


def command_at_stake(command: str, folder: str) -> bool:
    """Whether the command itself needs full review, even inside a sandbox."""
    if not _is_plain_single_line(command, 80):
        return True
    # Only `&&` is permitted as a separator; reject all other shell operators and escapes.
    if re.search(r"[$`<>(){}|;\\]", command) or re.search(r"(?<!&)&(?!&)|&&&", command):
        return True
    root_real = os.path.realpath(folder) if folder else ""
    cwd = root_real
    segments = command.split("&&")
    has_command = False
    for raw in segments:
        chunk = raw.strip()
        if not chunk:
            return True
        try:
            part = shlex.split(chunk, posix=True)
        except ValueError:
            return True
        if not part or any("&" in token for token in part):
            return True
        if part[0] == "cd":
            if len(part) != 2 or not root_real or part[1].startswith("-"):
                return True
            target = os.path.realpath(os.path.join(cwd, os.path.expanduser(part[1])))
            if target != root_real and not target.startswith(root_real + os.sep):
                return True
            cwd = target
            continue
        if not _is_safe_segment(part):
            return True
        has_command = True
    if not has_command:
        return True
    # Even an ordinary test command can invoke a project script that publishes.
    from .stakes.serious import serious

    return bool(folder) and serious(command, folder)


def fits_banner(approval: ApprovalRequest, body: str) -> bool:
    """True only when a single-line command <= 80 chars appears verbatim in the banner body."""
    if approval.tool_name != "run_command":
        return False
    command = _command_text(approval)
    if not _is_plain_single_line(command, 80):
        return False
    return bool(body) and command in body


def _unwrap_wrappers(part: list[str], place: Path) -> tuple[list[str], Path, bool]:
    """Strip env, command, sudo, and xargs prefixes without mutating the caller's cwd."""
    from_xargs = False
    expansions = 0
    while part:
        base = os.path.basename(part[0])
        if base == "env":
            idx = 1
            while idx < len(part):
                tok = part[idx]
                if tok == "--":
                    idx += 1
                    break
                if tok == "-S" and idx + 1 < len(part):
                    expansions += 1
                    if expansions > 8:
                        return part[idx:], place, from_xargs
                    try:
                        nested = shlex.split(part[idx + 1], posix=True)
                    except ValueError:
                        return part[idx:], place, from_xargs
                    part = [*nested, *part[idx + 2 :]]
                    idx = 0
                    continue
                if tok.startswith("-S") and len(tok) > 2:
                    expansions += 1
                    if expansions > 8:
                        return part[idx:], place, from_xargs
                    try:
                        nested = shlex.split(tok[2:], posix=True)
                    except ValueError:
                        return part[idx:], place, from_xargs
                    part = [*nested, *part[idx + 1 :]]
                    idx = 0
                    continue
                if tok == "-C" and idx + 1 < len(part):
                    place = place / os.path.expanduser(part[idx + 1])
                    idx += 2
                elif tok in _ENV_VALUE_FLAGS and idx + 1 < len(part):
                    idx += 2
                elif tok.startswith("-"):
                    idx += 1
                elif "=" in tok and tok.split("=", 1)[0].isidentifier():
                    idx += 1
                else:
                    break
            part = part[idx:]
        elif base == "command":
            idx = 1
            stops_exec = False
            while idx < len(part):
                tok = part[idx]
                if tok == "--":
                    idx += 1
                    break
                if tok in ("-v", "-V"):
                    stops_exec = True
                    break
                if tok == "-p":
                    idx += 1
                else:
                    break
            if stops_exec:
                return [], place, from_xargs
            part = part[idx:]
        elif base == "sudo":
            idx = 1
            while idx < len(part):
                tok = part[idx]
                if tok == "--":
                    idx += 1
                    break
                if tok in _SUDO_VALUE_FLAGS and idx + 1 < len(part):
                    idx += 2
                elif tok.startswith("-"):
                    idx += 1
                else:
                    break
            part = part[idx:]
        elif base == "xargs":
            from_xargs = True
            idx = 1
            while idx < len(part):
                tok = part[idx]
                if tok == "--":
                    idx += 1
                    break
                if tok in _XARGS_VALUE_FLAGS and idx + 1 < len(part):
                    idx += 2
                elif tok.startswith("-"):
                    idx += 1
                else:
                    break
            part = part[idx:]
        else:
            break
    return part, place, from_xargs


def _unwrap_git(part: list[str]) -> list[str]:
    """Return the git subcommand and its arguments after skipping global flags."""
    idx = 1
    while idx < len(part):
        tok = part[idx]
        if tok == "--":
            idx += 1
            break
        if tok in ("-C", "-c", "--git-dir", "--work-tree") and idx + 1 < len(part):
            idx += 2
        elif tok.startswith("-C") and len(tok) > 2:
            idx += 1
        elif tok.startswith(("--git-dir=", "--work-tree=", "--exec-path=")):
            idx += 1
        elif tok in ("--no-pager", "-P", "--literal-pathspecs", "--no-optional-locks"):
            idx += 1
        else:
            break
    return part[idx:]


def _host_from_url(raw: str) -> str | None:
    if "://" in raw:
        return urlparse(raw).hostname
    candidate = raw.split("/", 1)[0].split(":", 1)[0].strip()
    return candidate if "." in candidate else None


def _takes_next_arg(tok: str, short_value_chars: frozenset[str]) -> bool:
    for pos, ch in enumerate(tok[1:], start=1):
        if ch in short_value_chars:
            return pos == len(tok) - 1
    return False


def _remote_host(base: str, part: list[str]) -> str | None:
    args = part[1:]
    if base in ("curl", "wget"):
        value_flags = _CURL_VALUE_FLAGS if base == "curl" else _WGET_VALUE_FLAGS
        short_value_chars = _CURL_SHORT_VALUE_CHARS if base == "curl" else _WGET_SHORT_VALUE_CHARS
        idx = 0
        while idx < len(args):
            tok = args[idx]
            if tok == "--":
                idx += 1
                while idx < len(args):
                    if host := _host_from_url(args[idx]):
                        return host
                    idx += 1
                return None
            if tok == "--url" and idx + 1 < len(args):
                return _host_from_url(args[idx + 1])
            if tok.startswith("--url="):
                return _host_from_url(tok.split("=", 1)[1])
            if tok in value_flags:
                idx += 2
                continue
            if tok.startswith("-") and not tok.startswith("--"):
                idx += 2 if _takes_next_arg(tok, short_value_chars) else 1
                continue
            if tok.startswith("-"):
                idx += 1
                continue
            if host := _host_from_url(tok):
                return host
            idx += 1
        return None
    if base == "ssh":
        idx = 0
        while idx < len(args):
            tok = args[idx]
            if tok in _SSH_VALUE_FLAGS:
                idx += 2
                continue
            if tok.startswith("-"):
                idx += 1
                continue
            return tok.rsplit("@", 1)[-1]
        return None
    if base in ("scp", "rsync"):
        for tok in args:
            if tok.startswith("-"):
                continue
            if match := re.match(r"^(?:[^/@:\s]+@)?([^/:\s]+):", tok):
                return match[1]
        return None
    if base == "gh":
        return "github.com"
    if base in ("npm", "pnpm", "yarn") and args[:1] == ["publish"]:
        return "npmjs.org"
    if base == "twine" and args[:1] == ["upload"]:
        return "pypi.org"
    return None


def _is_git_dry_run(args: list[str]) -> bool:
    idx = 0
    while idx < len(args):
        tok = args[idx]
        if tok == "--":
            return False
        if tok in ("-n", "--dry-run"):
            return True
        if tok in ("-e", "--exclude"):
            idx += 2
            continue
        if tok.startswith("--exclude="):
            idx += 1
            continue
        if tok.startswith("-") and not tok.startswith("--"):
            for ch in tok[1:]:
                if ch == "e":
                    break
                if ch == "n":
                    return True
        idx += 1
    return False


def _git_stake(git_args: list[str]) -> str | None:
    if not git_args:
        return None
    sub, rest = git_args[0], git_args[1:]
    if sub == "reset" and "--hard" in rest:
        return words.THROWS_AWAY
    if sub == "clean" and not _is_git_dry_run(rest):
        return words.THROWS_AWAY
    if sub == "checkout" and "--" in rest:
        return words.THROWS_AWAY
    if sub == "restore" and (
        "--worktree" in rest or "-W" in rest or ("--staged" not in rest and "-S" not in rest)
    ):
        return words.THROWS_AWAY
    if sub == "push":
        is_forced = any(
            word in ("-f", "--force", "--force-with-lease") or word.startswith("+") for word in rest
        )
        return words.OVERWRITES_SERVER if is_forced else words.PUSHES
    return None


def _command_at_stake(command: str, folder: str, *, truncate: bool = True) -> str | None:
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
    for raw_part in filter(None, parts):
        if os.path.basename(raw_part[0]) == "cd" and len(raw_part) == 2:
            place = place / os.path.expanduser(raw_part[1])
            continue
        part, effective_place, from_xargs = _unwrap_wrappers(raw_part, place)
        if not part:
            continue
        base = os.path.basename(part[0])
        if base in ("rm", "unlink", "shred"):
            wanted = [word for word in part[1:] if not word.startswith("-")]
            found = [path for word in wanted for path in _matching(word, effective_place)]
            if found:
                at = at if deleted else len(stakes)
                deleted += found
            elif from_xargs and not wanted:
                stakes.append(words.DELETES_FILES)
        elif base == "find" and "-delete" in part[1:]:
            stakes.append(words.DELETES_FILES)
        elif base == "mv":
            targets = [word for word in part[1:] if not word.startswith("-")]
            if any(word in ("-f", "--force") for word in part[1:]) or (
                len(targets) >= 2 and (effective_place / os.path.expanduser(targets[-1])).exists()
            ):
                stakes.append(words.OVERWRITES_FILES)
        elif base == "dd" and any(word.startswith("of=") for word in part[1:]):
            stakes.append(words.OVERWRITES_FILES)
        elif base == "git" and (git_stake := _git_stake(_unwrap_git(part))):
            stakes.append(git_stake)
        elif base in ("curl", "wget", "ssh", "scp", "rsync", "gh", "twine") or (
            base in ("npm", "pnpm", "yarn") and part[1:2] == ["publish"]
        ):
            stakes.append(words.sends_data(_remote_host(base, part)))
        elif base not in _HARMLESS:
            # Only what comes after the stake is said by name.
            others.append(
                (short_command if truncate else _first_line)(shlex.join(part)) if stakes or deleted else ""
            )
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
