"""What happens in a session, in the words the apps use too. No name of a tool gets through."""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

MODES = {
    "ask": "answers and changes nothing",
    "plan": "makes a plan and changes nothing",
    "agent": "asks before it changes a file or runs a command",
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


def one_line(text: str, limit: int = 100) -> str:
    lines = [line.strip() for line in plain(text).splitlines() if line.strip()]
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
    return f"{whole // 3600} h{rest}"


def count(number: int, one: str, many: str | None = None) -> str:
    return f"{number} {one if number == 1 else many or one + 's'}"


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
        return at.strftime("%H:%M")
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


_FAILED = re.compile(r"\b(\d{1,6}) (?:failed|failures?|errors?)\b")
_CUT = {"Interrupted": ", stopped", "Cancelled": ", stopped", "Skipped": ", skipped", "Blocked": ", held back"}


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
        words, code = ("Searching for" if is_running else "Searched for"), value("query") or "something"
    elif name in ("git_status", "git_diff"):
        words, code = ("Looking at" if is_running else "Looked at"), "the changes"
    elif name in ("update_plan", "update_focus"):
        words, code = ("Updating" if is_running else "Updated"), "the plan"
    elif name == "ask_user":
        words, code = ("Asks" if is_running else "Asked"), "you a question"
    elif name == "web_search":
        words = "Searching the web for" if is_running else "Searched the web for"
        code = value("query") or "something"
    elif name == "web_fetch":
        words, code = ("Reading" if is_running else "Read"), web_place(value("url")) or "a web page"
    elif name == "helper":
        words = "A helper works on" if is_running else "A helper worked on"
        code = one_line(value("task"), 80) or "a part"
    else:
        words = "Using" if is_running else "Used"
        code = value("tool") or plain(name).replace("_", " ")

    step = Step(words, code, added=added, removed=removed)
    if status == "error":
        step.is_bad, step.rest, step.added, step.removed = True, ", did not work", 0, 0
        if output.startswith("Command timed out"):
            step.rest = ", took too long"
        elif name == "run_command":
            failed = next((m[1] for m in _FAILED.finditer(output) if int(m[1])), None)
            step.rest = f", {failed} failed" if failed else ", failed"
    elif status == "rejected":
        cut = next((words for start, words in _CUT.items() if output.startswith(start)), None)
        step.words, step.rest = _not_done(name, is_new=words == "Wrote"), cut or ", you said no"
        step.added = step.removed = 0
    return step


def _not_done(name: str, *, is_new: bool) -> str:
    if name == "run_command":
        return "Did not run"
    if name in ("write_file", "edit_file"):
        return "Did not write" if is_new else "Did not change"
    return "Left out"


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
    path = plain(str(args.get("path") or ""), strict=True)
    if name == "run_command":
        command = approval.get("command") or str(args.get("command") or "")
        warning = "It can write anywhere on your Mac." if approval.get("sandboxed") is False else ""
        return Wish("Run this command?", command=plain(command.strip(), strict=True), warning=warning)
    if name in ("write_file", "edit_file"):
        diff = approval.get("diff_preview") or ""
        is_new = name == "write_file" and not lines_changed(diff)[1]
        wish = Wish(f"{'Create' if is_new else 'Change'} {path or 'a file'}?", diff=diff, is_file=True)
    elif name == "web_fetch":
        return Wish("Open this web page?", command=plain(str(args.get("url") or ""), strict=True))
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
    steps = session.get("plan_steps") or []
    still_open = sum(s.get("status") in ("pending", "in_progress") for s in steps)
    left = f", {still_open} of {count(len(steps), 'step')} still open" if still_open else ""
    outcome = run.get("outcome")
    if outcome == "error":
        detail = one_line(run.get("detail") or "", 400).rstrip(".")
        return f"Something went wrong{': ' + detail if detail else ''}", False
    if outcome == "cut_off":
        return "Its answer got too long and was cut off", False
    if outcome == "turn_limit":
        return f"It reached its limit of {run.get('detail') or 25} turns{left}", False
    if outcome == "interrupted":
        return f"It was cut off when Hypergravity closed{left}", False
    if outcome == "stopped":
        return f"You stopped it{left}", False
    if outcome == "empty":
        return f"It stopped without an answer{left}", False
    return (f"It stopped{left}", False) if left else ("Done", True)


def state_of(session: dict[str, Any]) -> tuple[str, str]:
    """A kind (`waiting`, `working`, `done`, `open`, `new`) and the words for a list."""
    state = session.get("active_state")
    if session.get("has_pending_approval") or state == "waiting_approval":
        return "waiting", "waits for your approval"
    if session.get("has_pending_question") or state == "waiting_answer":
        return "waiting", "waits for your answer"
    if session.get("is_active"):
        since = moment(session.get("active_started_at"))
        took = f", {span((datetime.now().astimezone() - since).total_seconds())}" if since else ""
        words = {"loading_model": "loads the model", "streaming": "writes", "thinking": "thinks"}
        return "working", words.get(state or "", "works") + took
    if not session.get("message_count"):
        return "new", "nothing asked yet"
    words, is_good = ending_of(session)
    return ("done" if is_good else "open"), words[0].lower() + words[1:]


def took(session: dict[str, Any]) -> str:
    run = session.get("last_run") or {}
    start, end = moment(run.get("started_at")), moment(run.get("ended_at"))
    return span((end - start).total_seconds()) if start and end and end > start else ""
