"""Every text about the work of a session, and about who can work here, that a person reads in the
iPhone app, the Mac app and `hyg`.

How they are written stands in docs/voice.md. Whoever changes a text changes nothing else: the names
and the arguments stay. No other file makes such a text, and the tests take theirs from here.

What holds for all of them:
- A `Line` stands under the title of a session in a list. 60 characters at most and no period at the
  end. The important words come first, because the iPhone cuts the end.
- A `Button` has three words at most. It says what happens when it is pressed.
- A `Note` stands small next to a button. 60 characters at most.
- A `Part` is a piece of a line. What it goes into stands in its comment.
- A `Sentence` stands alone, with its period. 160 characters at most.
- A `Question` stands alone and ends with a question mark. 160 characters at most.
- A `Message` goes to an agent and stands in the conversation as if the person had written it. It
  can have several paragraphs.
- What stands between backticks is shown as code.
- Names of sessions, agents, branches, files and commands are put in as they are. A line that gets
  too long through them is cut at a word, with an ellipsis.
"""

from __future__ import annotations

import re
from pathlib import Path

from .files.hiding import without_secrets
from .hyg.words import count, number_of_gigabytes, span

# ECMA-48 CSI (including colon-separated SGR), OSC, DCS/SOS/PM/APC, and charset/two-byte escapes.
_ANSI_CODES = re.compile(r"(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]")
_OSC_CODES = re.compile(r"\x1b\][^\x07\x1b\n]*(?:\x07|\x1b\\|(?=\n|$))")
_DCS_CODES = re.compile(r"\x1b[PX^_][^\x1b\n]*(?:\x1b\\|(?=\n|$))")
_ESC_CODES = re.compile(r"\x1b(?:[()*+\-./%#][A-Za-z0-9]|[0-9A-Za-z=>\\~|}])")
_MAX_SAID = 300
_MAX_LIMIT_SAID = 500

Line = Button = Note = Part = Sentence = Question = Message = str


def _large(branch: str) -> str:
    """A branch at the start of a line. Only the usual names are words that can be written large."""
    return branch.capitalize() if branch in ("main", "master") else branch


def files_named(paths: list[str]) -> str:
    first = Path(paths[0]).name
    # Only the whole path tells two files with the same name apart.
    if any(Path(path).name == first for path in paths[1:]):
        first = paths[0]
    return first if len(paths) == 1 else f"{first} and {len(paths) - 1} more"


def strip_escapes(text: str) -> str:
    stripped = _DCS_CODES.sub("", _OSC_CODES.sub("", text))
    stripped = _ESC_CODES.sub("", _ANSI_CODES.sub("", stripped))
    # Replace control chars other than line breaks with spaces so adjacent words stay separate.
    plain = "".join(ch if ch.isprintable() or ch == "\n" else " " for ch in stripped)
    lines = [" ".join(line.split()) for line in plain.splitlines() if line.strip()]
    return " ".join(lines)


def clean_said(text: str) -> str:
    return without_secrets(strip_escapes(text))


def clean_error(said: str, limit: int = _MAX_LIMIT_SAID) -> str:
    cleaned = clean_said(said)
    if not cleaned:
        return ""
    return _trim_words(cleaned, limit) if len(cleaned) > limit else cleaned


def _trim_words(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit]
    if text[limit].isspace() and len(cut.rstrip()) < limit:
        short = cut.rstrip()
    elif " " in cut:
        short = cut.rsplit(None, 1)[0]
    else:
        short = cut[: limit - 1]
    return short.rstrip(" ,;:") + "…"


# An error from another program: one plain sentence first, then the cleaned original behind it.
def program_failed(opening: str, said: str, *, empty: str | None = None) -> str:
    cleaned = clean_said(said)
    if not cleaned:
        return empty or opening
    if len(cleaned) > _MAX_SAID:
        return f"{opening} It said: {_trim_words(cleaned, _MAX_SAID)}"  # words: draft
    if cleaned[-1] in ".!?…":
        return f"{opening} It said: {cleaned}"  # words: draft
    if len(cleaned) == _MAX_SAID:
        return f"{opening} It said: {_trim_words(cleaned, _MAX_SAID - 1)}"  # words: draft
    return f"{opening} It said: {cleaned}."  # words: draft


# ------------------------------------------------------------------ it is over

# A new session. Nobody has written to it yet. No button.
NOTHING_ASKED: Line = "Nothing asked yet"

# It answered and changed no file, and nobody has opened the session since. No button.
ANSWERED_UNREAD: Line = "Answered, unread"

# The same, once a person has opened it.
ANSWERED: Line = "Answered"


# It changed files in a folder that has no Git, or the part of Hypergravity that reads Git is not
# there. So nothing is said about commits, branches or main. `folder` is the name of the folder.
def changed_in_folder(files: int, folder: str) -> Line:
    return f"{count(files, 'file')} changed in {folder}"


# It changed files and has just ended. For a second or two nobody knows more yet.
def changed(files: int) -> Line:
    return f"{count(files, 'file')} changed"


# It changed files, and nobody has chosen checks (such as the tests) for this project. The button
# is "Merge into main" or "Commit".
def changed_without_checks(files: int) -> Line:
    return f"{count(files, 'file')} changed, no checks chosen"


# It changed files, and the project has checks that were chosen. They have not run for the files as
# they are now, for example because something was changed by hand since. The button is "Run checks".
def changed_not_checked(files: int) -> Line:
    return f"{count(files, 'file')} changed, checks not run"


# The same, because a person stopped the checks.
def changed_checks_stopped(files: int) -> Line:
    return f"{count(files, 'file')} changed, checks stopped"


# All checks passed for exactly these files. `checks` counts the single tests where a tool says how
# many there were, and one for each check where it does not. The button is "Merge into main" or
# "Commit".
def checks_passed(checks: int) -> Line:
    return f"{count(checks, 'check')} passed"


# The same with a single check that does not count tests. `check` is its name, usually the command,
# such as npm run build.
def check_passed(check: str) -> Line:
    return f"{check} passed"


# Added to the two lines above when Git can merge it into main as it is.
def and_no_clash(passed: Line) -> Line:
    return f"{passed}, no clash"


# Added to the same two lines when another session (`title`) that is not in main yet has changed the
# same lines. This one can be merged anyway. The other one has to deal with it then.
def but_clashes(passed: Line, title: str) -> Line:
    return f"{passed}, clashes with {title}"


# It worked right on main. Everything is committed, but the commits are not on the server (GitHub)
# yet. The button is "Push".
def only_on_this_mac(commits: int) -> Line:
    return f"{count(commits, 'commit')} {'is' if commits == 1 else 'are'} only on your Mac"


# The work is finished: it was merged, and every line it added was found in main. `lines` can be 0
# or 1, for example when it only deleted something.
def all_in_main(lines: int, branch: str | None) -> Line:
    if not branch:
        return f"All {lines} lines merged" if lines > 1 else "Merged"  # words: draft
    return f"All {lines} lines in {branch}" if lines > 1 else f"Merged into {branch}"


# The same, but later work has changed `changed` of these lines in main since. Nothing is wrong: they
# all arrived, for example before another piece of work wrote both wishes into one line.
def in_main_and_changed(lines: int, changed: int, branch: str | None) -> Line:
    if not branch:
        if changed == lines:
            return "Merged, all changed later"  # words: draft
        return f"{lines - changed} of {lines} lines merged, {changed} changed later"  # words: draft
    if changed == lines:
        return f"In {branch}, all changed later"
    return f"{lines - changed} of {lines} lines in {branch}, {changed} changed later"


# Added to one of the two lines above once its copy was taken away, and only when Git ignores a file
# there that the project does not have, such as .env. Then the copy is in the Trash and not deleted.
def and_in_trash(line: Line) -> Line:
    return f"{line}, copy in Trash"


# --- its pull request on GitHub. `number` is its number there. Nothing is open on this Mac any more:
# all commits were pushed. The button is "Open on GitHub", which shows its page on GitHub. ---


# Checks run there right now. Nobody has to do anything.
def request_waits_for_checks(number: int) -> Line:
    return f"Waiting for checks on pull request {number}"


# Somebody has to look at it before it may be merged. Nobody here has to do anything.
def request_waits_for_review(number: int) -> Line:
    return f"Waiting for review on pull request {number}"


# Everything is fine there. A person merges it on GitHub.
def request_can_be_merged(number: int) -> Line:
    return f"Pull request {number} ready to merge"


# It was opened as a draft. A person has to say on GitHub that it is ready.
def request_is_draft(number: int) -> Line:
    return f"Pull request {number} is a draft"


# Somebody has looked at it and asks for changes. A person reads that, and tells the agent.
def request_needs_changes(number: int) -> Line:
    return f"Changes requested on pull request {number}"


# On GitHub `branch` has changed the same lines, so it cannot be merged there. This Mac does not have
# those commits yet.
def request_clashes(number: int, branch: str | None) -> Line:
    if not branch:
        return f"Pull request {number} clashes on GitHub"  # words: draft
    return f"Pull request {number} clashes with {branch} on GitHub"


# `failed` of the checks on GitHub failed.
def request_checks_failed(failed: int, number: int) -> Line:
    return f"{count(failed, 'check')} failed on pull request {number}"


# It was merged on GitHub. This Mac does not have the new main yet, so nobody has looked for the lines
# there. No button.
def request_was_merged(number: int) -> Line:
    return f"Pull request {number} merged"


# It was merged. The Mac was too busy, so not every line was looked for in main yet. That goes on by
# itself. No button.
def merged_and_looks(branch: str | None) -> Line:
    if not branch:
        return "Merged, verifying lines"  # words: draft
    return f"Merged into {branch}, verifying lines"


# It was merged, but someone has changed the files so much since that not every line can be followed.
# Nothing has to be wrong.
def merged_but_unclear(branch: str | None) -> Line:
    if not branch:
        return "Merged, couldn’t verify all lines"  # words: draft
    return f"Merged into {branch}, couldn’t verify all lines"


# ------------------------------------------------------------ it needs a person


# It was merged, but some lines it added are not in main now: a clash was sorted out wrongly, somebody
# took the work back with a revert, or main was replaced by a history without it. The most serious line
# of all. The button shows the lines, or merges them again where that is possible.
def lines_lost(lines: int, branch: str | None) -> Line:
    if not branch:
        return f"{count(lines, 'line')} missing after merge"  # words: draft
    return f"{count(lines, 'line')} missing from {branch}"


# Main has changed the same lines as this work since it began, so the two cannot be merged without a
# decision. `files` are the files with such lines, one at least.
def main_changed_same_lines(branch: str | None, files: list[str]) -> Line:
    if not branch:
        return f"Same lines changed in {files_named(files)}"  # words: draft
    return f"{_large(branch)} changed the same lines in {files_named(files)}"


# Shown as the other side of a clash when the target branch name is not known.
TARGET_BRANCH: Part = "Target branch"  # words: draft


# Checks failed. The numbers count single tests where a tool says how many there were. The buttons
# are "Fix checks" and "Show checks".
def checks_failed(failed: int, checks: int) -> Line:
    return f"{failed} of {count(checks, 'check')} failed"


# The same with checks that do not count tests. `check` is the name of the first one that failed,
# usually the command. `others` is how many failed besides that one.
def check_failed(check: str, others: int) -> Line:
    return f"{check} failed, and {others} more" if others else f"{check} failed"


# A check ran for so long that it was ended (after 15 minutes).
def check_took_too_long(check: str) -> Line:
    return f"{check} timed out"


# A check needs a program that is not on this Mac. `program` is its command, such as npm.
def not_installed(program: str) -> Line:
    return f"{program} is not installed"


# A check runs in a folder below the project that is not there any more.
def check_folder_is_gone(folder: str) -> Line:
    return f"Folder {folder} not found"


# A check could not start, and nobody can say why.
def check_did_not_start(check: str) -> Line:
    return f"{check} couldn’t start"


# Only in the list of checks: a person stopped this one.
def check_was_stopped(check: str) -> Line:
    return f"{check} stopped"


# Only in the list of checks: it had to run in the folder itself, and files changed there meanwhile.
# So its result says nothing.
def changed_while_checking(check: str) -> Line:
    return f"Files changed during {check}"


# The person pressed Stop, and files were changed before that. `step` is a text of `step_of_plan`,
# or None without a plan.
def you_stopped_it(files: int, step: str | None) -> Line:
    return f"Stopped by you{f' at {step}' if step else ''}, {count(files, 'file')} changed"


# The person pressed Stop before it changed anything.
YOU_STOPPED_IT_EARLY: Line = "Stopped by you, no files changed"

# The person pressed Stop, in a session from an older version. Whether files were changed is unknown.
YOU_STOPPED_IT: Line = "Stopped by you"


# It ended with an error. `reason` is the first sentence of what the agent or the server said.
def failed(reason: str) -> Line:
    return f"Stopped: {reason}"


# It ended with an error that says nothing.
FAILED: Line = "Stopped with an error"


# It worked for as many turns as one message allows, and is not done. `turns` is a number, or empty.
def too_many_turns(turns: str) -> Line:
    return f"Reached {turns}-turn limit" if turns else "Reached turn limit"


# Its last answer was longer than the model can write at once.
CUT_OFF: Line = "Answer cut off, too long"

# Hypergravity was closed, or the Mac was turned off, while it was working.
INTERRUPTED: Line = "Cut off when Hypergravity closed on your Mac"

# It ended without saying or changing anything.
WITHOUT_ANSWER: Line = "Stopped without an answer"


# It was to be merged into main, and that did not work for a reason that is neither a clash nor a
# check. Main was not touched. `reason` is one of the texts below, or what Git said. The button is
# "Try again".
def not_landed(branch: str | None, reason: str) -> Line:
    if not branch:
        return f"Not merged, {reason}"  # words: draft
    return f"Not merged into {branch}, {reason}"


# Someone has changes in the folder of main that are not committed, in the same files. All of the
# following go into `not_landed`, and have 40 characters at most.
def open_changes_in(files: list[str]) -> Part:
    return f"commit {files_named(files)} first"


# Others merged into main each time it was about to be merged, three times in a row.
def kept_moving(branch: str | None) -> Part:
    if not branch:
        return "the target branch kept changing"  # words: draft
    return f"{branch} kept changing"


# Someone is in the middle of a merge or a rebase in the folder of main.
IN_THE_MIDDLE: Part = "merge already in progress"


# Both sides have a new file with the same name, one with capitals and one without, such as README.md
# and Readme.md. Git keeps both, a Mac has room for one, so one of them would be gone after the merge.
# The agent has to give one of them another name.
def differ_in_capitals(files: list[str]) -> Part:
    return f"same name on macOS: {files_named(files)}"


# A new file looks as if it held keys or passwords, so nothing was committed.
def may_hold_secrets(path: str) -> Part:
    return f"{Path(path).name} may contain secrets"


# The part of Hypergravity that reads Git gave no answer.
COULD_NOT_LOOK: Part = "couldn’t read Git"


# A check was stopped, or could say nothing because files changed while it ran.
def said_nothing(check: str) -> Part:
    return f"{check} didn’t finish"


# Clear test-guard findings stopped landing and auto-fix.
# words: draft
def tests_bent(checks: int, paths: list[str], kinds: set[str] | None = None) -> Line:
    if kinds == {"check_weakened"}:
        fact = f"{count(checks, 'check')} weakened"  # words: draft
    elif kinds == {"test_skipped"}:
        fact = f"{count(checks, 'test')} skipped"  # words: draft
    elif kinds == {"test_removed"}:
        fact = f"{count(checks, 'test')} removed"  # words: draft
    elif kinds == {"check_removed"}:
        fact = f"{count(checks, 'check')} removed"  # words: draft
    else:
        fact = f"{count(checks, 'check')} changed"
    return f"Stopped: {fact} in {files_named(paths)}"


# Chosen checks still fail after all automatic fix rounds ran.
# words: draft
def rounds_exhausted(failed: int, checks: int, rounds: int) -> Line:
    return f"{failed} of {count(checks, 'check')} failed after {count(rounds, 'round')}"


LANDING_INTERRUPTED: Line = "Merge interrupted, check files before retrying"


# ------------------------------------------------------ the limit is used up


# The plan the person pays for allows no more for now, and the time of the new start is known.
# `name` is the agent (Claude Code, Codex, Antigravity), `at` a text of `at_a_time`.
def limit_starts_again(name: str, at: str) -> Line:
    return f"{name} limit resets {at}"


# The same, and another agent could take over. `left` is how much of its limit it has left, in
# percent. Shown only if it fits, otherwise the line above.
def limit_and_who_is_left(name: str, at: str, other: str, left: int) -> Line:
    return f"{name} limit resets {at}, {other} has {left}% left"


# The same, and nobody knows when it starts again.
def limit_used_up(name: str) -> Line:
    return f"{name} limit reached"


# The time of the new start has come, and nobody asked for it to go on by itself.
def limit_is_over(name: str) -> Line:
    return f"{name} can resume"


# The person chose to wait. It goes on by itself at that time.
def goes_on_at(at: str) -> Line:
    return f"Resuming {at}"


# --------------------------------------------------------------- stop guards

# Shown when a guard stops a run on a folder that has no undo snapshot.
GUARD_NO_SNAPSHOT: Sentence = "No checkpoint for this folder. Check changed files before continuing."  # words: draft


# Stopped after repeating the same error. `at` comes from `at_a_time`, or is empty.
def guard_same_error(at: str, times: int) -> Line:
    when = f" {at}" if at else ""
    return f"Stopped{when}, same error {count(times, 'time')}"  # words: draft


# Same as above when files can be undone. Shown only when it fits within 60 characters.
def guard_same_error_saved(at: str, times: int) -> Line:
    return f"{guard_same_error(at, times)}, files are saved"  # words: draft


# Stopped after turns with no progress. `at` comes from `at_a_time`, or is empty.
def guard_no_progress(at: str, turns: int) -> Line:
    when = f" {at}" if at else ""
    return f"Stopped{when}, {count(turns, 'turn')} with no progress"  # words: draft


# Stopped after no output for `seconds`. `at` comes from `at_a_time`, or is empty.
def guard_stall(at: str, seconds: int) -> Line:
    when = f" {at}" if at else ""
    return f"Stopped{when}, no output for {span(seconds)}"  # words: draft


# Stopped before or after emptying a large file.
def guard_file_emptied(file: str, before: bool) -> Line:
    name = Path(file).name or file or "a file"
    return f"Stopped {'before' if before else 'after'} emptying {name}"  # words: draft


# Stopped because disk space fell below the guard floor or dropped too fast.
def guard_disk_low(at: str, free_gb: float) -> Line:
    when = f" {at}" if at else ""
    return f"Stopped{when}, only {number_of_gigabytes(free_gb)} GB disk space left"  # words: draft


# Stopped because free disk space dropped sharply during the run.
def guard_disk_dropped(at: str, drop_gb: float) -> Line:
    when = f" {at}" if at else ""
    return f"Stopped{when}, disk space dropped {number_of_gigabytes(drop_gb)} GB"  # words: draft


# Refusal message returned to a local model when a write would empty a large file.
def guard_blocked_write_lines(file: str, old_lines: int, new_lines: int) -> Sentence:
    name = Path(file).name or file or "a file"
    return (  # words: draft
        f"Stopped before emptying {name} ({count(old_lines, 'line')} to {new_lines:,}). "
        "File is unchanged. Edit only the lines you mean to change."
    )


# Same refusal when triggered by byte size (for example a single-line minified file).
def guard_blocked_write_bytes(file: str, old_bytes: int, new_bytes: int) -> Sentence:
    name = Path(file).name or file or "a file"
    return (  # words: draft
        f"Stopped before emptying {name} ({count(old_bytes, 'byte')} to {new_bytes:,}). "
        "File is unchanged. Edit only the part you mean to change."
    )


# It went on by itself at that time, and the limit was still used up. It waits once more.
def still_used_up(at: str) -> Line:
    return f"Still at limit, resuming {at}"


# How a time is said. Goes into the lines and buttons about limits. `time` looks like 4:00 PM.
# `day` is None for today, "tomorrow", a weekday (Monday), or a date (Jan 4).
def at_a_time(time: str, day: str | None) -> Part:
    return f"{day} at {time}" if day else f"at {time}"


# Goes into `at_a_time` for the day after today.
TOMORROW: Part = "tomorrow"

# Goes into `at_a_time` for the day before today.
YESTERDAY: Part = "yesterday"  # words: draft


# ------------------------------------------------ what it does at this moment

# The agent has not said yet what it does.
WORKS: Line = "Working"


# Added to any of the lines below while the agent follows a plan. The two together have 60
# characters at most, and `doing` is what gets cut.
def with_step(doing: str, step: str) -> Line:
    return f"{doing}, {step}"


# How far it is in its plan. Goes into `with_step` and `you_stopped_it`.
def step_of_plan(number: int, of: int) -> Part:
    return f"step {number} of {of}"


# The agent is done, and the checks of the project run. `check` is the name of the one that runs,
# usually the command. `others` is how many have not ended besides it.
def runs_checks(check: str, others: int) -> Line:
    return f"Running {check} and {others} more" if others else f"Running {check}"


# Its checks wait, because checks of other sessions run and the Mac should stay quick.
WAITS_FOR_CHECKS: Line = "Waiting for other checks"

# The person pressed "Merge into main". The next six lines say how far it is, in this order. Some
# are only there for a moment. First: another session of the project (`title`) is merged before it.
def waits_for(title: str) -> Line:
    return f"Waiting for {title}"


# It commits what is not committed yet.
def commits_files(files: int) -> Line:
    return f"Committing {count(files, 'file')}"


# It looks whether main has changed the same lines in the meantime.
def compares_with(branch: str | None) -> Line:
    if not branch:
        return "Checking for clashes"  # words: draft
    return f"Comparing with {branch}"


# Main has new commits. They come into the copy first, so that the checks run with them. After this
# the checks run, with the texts for that.
def takes_in(commits: int, branch: str | None) -> Line:
    if not branch:
        return f"Merging {count(commits, 'new commit')}"  # words: draft
    return f"Merging {count(commits, 'new commit')} from {branch}"


# Everything passed.
def merges_into(branch: str | None) -> Line:
    if not branch:
        return "Merging changes"  # words: draft
    return f"Merging into {branch}"


# It is merged. Now each line that it added is looked for in main.
def looks_for_every_line(branch: str | None) -> Line:
    if not branch:
        return "Verifying lines"  # words: draft
    return f"Verifying lines in {branch}"


# It writes what the person will read, not a file.
WRITES_ANSWER: Line = "Writing answer"


# It runs a command in the terminal. The command can be cut. None if it is not known yet.
def runs(command: str | None) -> Line:
    return f"Running `{command}`" if command else "Running a command"


# It writes a whole file. In this and the next ones None means that the name is not known yet.
def writes(file: str | None) -> Line:
    return f"Writing {file or 'a file'}"


# It changes a part of a file.
def changes(file: str | None) -> Line:
    return f"Changing {file or 'a file'}"


# It reads a file.
def reads(file: str | None) -> Line:
    return f"Reading {file or 'a file'}"


# It looks at the names of the files in a folder.
def looks_around(folder: str | None) -> Line:
    return f"Looking in {folder or 'the folder'}"


# It searches names or contents of files for a text.
def looks_for(what: str | None) -> Line:
    return f"Searching for `{what}`" if what else "Searching files"


# It asks Git what is different.
LOOKS_AT_CHANGES: Line = "Checking changes"

# It ticks off a step of its plan, or writes a new one.
UPDATES_PLAN: Line = "Updating plan"


# It searches the web. `what` is None when it did not say for what.
def searches_web(what: str | None) -> Line:
    return f"Searching the web for {what}" if what else "Searching the web"


# It opens a web page. `page` is the address without https://.
def reads_page(page: str | None) -> Line:
    return f"Reading {page or 'a web page'}"


# It has given a part of the work to a helper of its own. `task` is what the helper is to do.
def has_helper(task: str | None) -> Line:
    return f"Using another agent for {task or 'a task'}"


# It uses a tool that Hypergravity does not know. `tool` is the name the agent gives it.
def uses(tool: str) -> Line:
    return f"Using {tool}"


# ------------------------------------------------------------- a whole project

# These stand on the page of a project. On top is one line about all the work in it. `pieces` of work
# are not in main yet. `lost` of them were merged, and lines of them are missing there.
def on_their_way(pieces: int, lost: int, branch: str | None) -> Line:
    way = f"{count(pieces, 'item')} not in {branch} yet" if branch else f"{count(pieces, 'item')} not merged yet"  # words: draft
    return f"{way}, {lost} with missing lines" if lost else way


# The same when nothing is open.
def everything_is_in(branch: str | None) -> Line:
    if not branch:
        return "Everything is merged"  # words: draft
    return f"Everything is in {branch}"


# Small below one of the two. `pieces` of work arrived in the last seven days, maybe none.
def arrived_this_week(pieces: int, branch: str | None) -> Line:
    if not branch:
        return f"{count(pieces, 'item')} merged this week"  # words: draft
    return f"{count(pieces, 'item')} reached {branch} this week"


# On top, while the project is looked at for the first time. In a large one this takes a minute.
LOOKS_AT_PROJECT: Line = "Scanning project"

# On top, for a folder that Git does not know.
NO_GIT_HERE: Line = "No Git in this folder"


def selected_repositories(total: int) -> Line:
    return f"{count(total, 'repository', 'repositories')} selected"  # words: draft

# On top, for a folder with Git in which nobody has made a commit.
NOTHING_COMMITTED_HERE: Line = "No commits yet"

# On top, when the part of Hypergravity that reads Git is missing.
LOOKS_AT_NOTHING: Line = "Can’t read Git in this project"


# Titles of pieces of work that have no name of their own. Usually the title of the session, of the
# commit or of the branch stands there. Changes in the folder of the project itself, on main:
def changes_on(branch: str | None) -> Part:
    return f"Changes on {branch}" if branch else "Changes"  # words: draft


# Changes in another folder of the repository that is on no branch. `one` is the name of the folder.
def changes_in(one: str) -> Part:
    return f"Changes in {one}"


# Lines are missing that were committed on main itself.
def commits_on(branch: str | None) -> Part:
    return f"Commits on {branch}" if branch else "Commits"  # words: draft


# Someone put changes aside with `git stash` and gave them no name.
def stash_on(branch: str | None) -> Part:
    return f"Stash on {branch}" if branch else "Stash"


# A state of the files that was saved, without a name.
SAVED_STATE: Part = "Saved state"

# Commits that no branch has any more, for example after a branch was deleted.
WITHOUT_BRANCH: Part = "Commits without a branch"


# Below the title of a piece: how far it is. It was merged, and lines of it are missing. `lines` can
# be 0, when a whole file is missing.
def piece_is_lost(lines: int, files: int) -> Note:
    return f"{count(lines, 'line')} missing" if lines else f"{count(files, 'file')} missing"


# It has commits that are not in main, and maybe files that are not committed.
def piece_is_committed(commits: int, files: int) -> Note:
    return f"{count(commits, 'commit')}, {count(files, 'uncommitted file')}" if files else f"{count(commits, 'commit')}, not merged"


# It has no commits yet, only changed files.
def piece_is_open(files: int) -> Note:
    return f"{count(files, 'uncommitted file')}"


# It is nowhere but in a stash.
ONLY_IN_STASH: Note = "Only in stash"

# Main differs from it, and nobody can say whether that was meant.
PIECE_IS_UNCLEAR: Note = "Unverified, needs review"

# All of it is in main. `branch` is the real name of that.
def piece_arrived(branch: str | None) -> Note:
    return f"In {branch}" if branch else "Merged"  # words: draft


# All of it was in main, and someone changed the lines later.
def piece_changed_later(branch: str | None) -> Note:
    return f"In {branch}, changed later" if branch else "Merged, changed later"  # words: draft


# There was no time to compare it.
NOT_COMPARED: Note = "Comparison timed out"

# Next to a program that still runs although the one that started it has ended, for example the
# server of an agent.
LEFT_OVER: Note = "Parent process ended"


# Next to a program that uses a lot. `cores` of the processor and `gigabytes` of memory.
def uses_much(cores: float, gigabytes: float) -> Note:
    return f"{cores:g} {'core' if cores == 1 else 'cores'}, {number_of_gigabytes(gigabytes)} GB memory"


# After "Stop" at such a program. `ports` are the ones it used, if any.
def has_ended(program: str, ports: list[int]) -> Sentence:
    if not ports:
        return f"{program} stopped."
    return f"{program} stopped. Port {ports[0]} is free." if len(ports) == 1 else f"{program} stopped. Its ports are free."


# It has ended, and another program has taken its port at once. `other` is that one.
def ended_but_port_is_used(program: str, port: int, other: str) -> Sentence:
    return f"{program} stopped, but {other} is now using port {port}."


# It was asked to end and does not. The button next to it ends it by force.
def does_not_end(program: str) -> Sentence:
    return f"{program} didn’t stop. You can force stop it."


# It had ended before anybody pressed "Stop".
HAD_ENDED: Sentence = "Already stopped."


# The person pressed "Remove copy", and something runs there, for example a server on `port`.
def still_runs_there(program: str, port: int | None) -> Sentence:
    where = f"{program} is still running in the copy" + (f" on port {port}" if port else "")
    return f"{where}. Stop it first."


# --------------------------------------------- it asks before it does something

# The line of a session that waits for a yes. The buttons are "Allow", "Deny" and, for a command,
# "Always here". Where Hypergravity can tell what would be gone, it says that. Otherwise it says
# what the agent wants.


# A command deletes files. `is_more` is true when there were too many to count to the end. `where` is
# the name of a folder, or a text of `in_two_places` or `in_places`. None when only single files are
# deleted, two at least.
def deletes_files(files: int, where: str | None, is_more: bool = False) -> Line:
    many = f"more than {files:,} files" if is_more else count(files, "file")
    return f"Deletes {many} in {where}" if where else f"Deletes {many}"


# A command deletes one file.
def deletes_file(name: str) -> Line:
    return f"Deletes {name}"


# A command deletes a folder with nothing in it.
def deletes_empty_folder(name: str) -> Line:
    return f"Deletes empty folder {name}"


# Goes into `deletes_files` when a command deletes in two places.
def in_two_places(one: str, two: str) -> Part:
    return f"{one} and {two}"


# The same for three or more.
def in_places(number: int) -> Part:
    return f"{number} places"


# `git reset --hard`: every change that is not in a commit is gone.
THROWS_AWAY: Line = "Discards uncommitted changes"

# `git push --force`: what is on the server (GitHub) is replaced.
OVERWRITES_SERVER: Line = "Overwrites the remote branch"

# `git push`: others can see it from then on.
PUSHES: Line = "Pushes to remote"


# One of the lines above, when the command goes on with one more thing.
def stake_then_runs(stake: str, command: str) -> Line:
    return f"{stake}, then runs `{command}`"


# The same with two things of the kind, such as deleting and pushing. `second` is one of the lines
# above as well.
def stake_then_stake(stake: str, second: str) -> Line:
    return f"{stake}, then {second[0].lower()}{second[1:]}"


# The same when it goes on with several things.
def stake_and_more(stake: str) -> Line:
    return f"{stake}, and does more"


# A command about which nothing can be said in advance.
def wants_to_run(command: str) -> Line:
    return f"Waiting to run `{command}`"


# It wants to make a file that is not there yet. `file` is its name, or where it is if that is not in
# the folder of the session. None if it is not known.
def wants_to_write(file: str | None) -> Line:
    return f"Waiting to create {file or 'a file'}"


# It wants to change a file that is there.
def wants_to_change(file: str | None) -> Line:
    return f"Waiting to change {file or 'a file'}"


# It wants to open a web page. `page` is the address without https://.
def wants_to_open(page: str | None) -> Line:
    return f"Waiting to read {page or 'a web page'}"


# It wants to search the web. `what` is None when it did not say for what.
def wants_to_search_web(what: str | None) -> Line:
    return f"Waiting to search the web for {what}" if what else "Waiting to search the web"


# It wants to use a tool that Hypergravity does not know.
def wants_to_use(tool: str) -> Line:
    return f"Waiting to use {tool}"


# --------------------------------------------------------------------- buttons

# It is working, or waits for something. Ends the work. What is changed stays changed.
STOP: Button = "Stop"

# It asks before it does something. Yes, this one time.
ALLOW: Button = "Allow"

# No. The agent hears that and goes on without it.
REFUSE: Button = "Deny"

# Yes, and never ask again for exactly this command in this project.
ALWAYS_ALLOW: Button = "Always here"

# The agent has a question. Opens it.
ANSWER: Button = "Answer"


# The limit is used up. Another agent takes the session over and goes on.
def use_agent(name: str) -> Button:
    return f"Use {name}"


# The limit is used up. Waits, and goes on by itself at that time. `at` is a text of `at_a_time`, so
# this one may have more than three words.
def go_on_at(at: str) -> Button:
    return f"Resume {at}"


# It ended with an error. Sends the same message once more.
TRY_AGAIN: Button = "Try again"

# It was stopped or cut off before it was done. The agent goes on with what is still open.
GO_ON: Button = "Continue"

# Puts the files of the session back to how they were before its last message. Can itself be undone.
UNDO_CHANGES: Button = "Undo changes"

# Lines did not arrive in main. Shows which ones, and where they were lost.
SHOW_LOST: Button = "Show missing lines"

# Main changed the same lines. The agent of the session takes both changes in, and says how.
FIX_CLASH: Button = "Resolve clash"

# The same. Shows both sides next to each other and changes nothing.
SHOW_CLASH: Button = "Show clash"

# Files were changed. Opens them.
SHOW_CHANGES: Button = "Show changes"

# Files were changed right on main. Makes a commit of them.
COMMIT: Button = "Commit"


# The work is in a copy of its own. Commits it, takes in what is new in main, and merges it.
def merge_into(branch: str | None) -> Button:
    return f"Merge into {branch}" if branch else "Merge"  # words: draft


# Instead of merging it: puts it on GitHub, for others to look at first.
PULL_REQUEST: Button = "Open pull request"

# It has a pull request. Opens its page on GitHub.
OPEN_REQUEST: Button = "Open on GitHub"

# No checks are chosen for the project. Opens the list of what was found (tests, build and so on).
CHOOSE_CHECKS: Button = "Choose checks"

# The chosen checks have not run for the files as they are now. Runs them.
RUN_CHECKS: Button = "Run checks"

# Checks failed. The agent of the session gets a message with what failed, and works on it.
FIX_CHECKS: Button = "Fix checks"

# The same. Opens the list with what each check wrote.
SHOW_CHECKS: Button = "Show checks"

# It worked right on main, and the commits are only on this Mac. Sends them to the server.
PUSH: Button = "Push"


# The work was merged into main on this Mac. Sends main to the server.
def push_branch(branch: str | None) -> Button:
    return f"Push {branch}" if branch else PUSH  # words: draft


# The work is in main. Its own copy of the folder is no longer needed. Shown as plain words, not as
# a filled button.
REMOVE_COPY: Button = "Remove copy"


# ----------------------------------------------------------------------- notes


# Next to "Use Codex": how much of its limit is left, in percent.
def has_left(name: str, left: int) -> Note:
    return f"{name} has {left}% left"


# Next to "Merge into main": main has new commits that this work does not have yet. They are taken in
# first. They touch other lines, so nothing is in the way.
def takes_in_first(commits: int, branch: str | None) -> Note:
    if not branch:
        return f"Merges {count(commits, 'new commit')} first"  # words: draft
    return f"Merges {count(commits, 'new commit')} from {branch} first"


# Next to "Merge into main": another session has changed the same lines and is not in main yet. This
# one can be merged now. The other one then has to deal with it. Its name can be long and stands
# elsewhere, so it is not repeated here.
OTHER_TAKES_IT_IN: Note = "Leaves a clash for the other session"


# --------------------------------------------------------- who can work here

# These stand under the name of an agent (Claude Code, Codex, Antigravity) in the list of all agents,
# where one also signs in. The Mac app and the iPhone app show the same text. `name` is the agent, and
# `typed` is something to type in Terminal on the Mac. The Mac app also has that command alone, with a
# button that copies it.


# Its program is not on this Mac. The button opens the page of the maker, where one gets it.
def not_on_this_mac(name: str) -> Sentence:
    return f"{name} isn’t installed on your Mac."


# Its program is there, but nobody is signed in to it. The button "Sign in" stands next to it.
def not_signed_in(name: str, typed: str) -> Sentence:
    return f"{name} isn’t signed in. Sign in here, or run `{typed}` in Terminal."


# The same for one that a person can only sign in to on the Mac (Antigravity). The iPhone shows this
# too, and has no button there.
def not_signed_in_mac_only(name: str, typed: str) -> Sentence:
    return f"{name} isn’t signed in. Sign in on your Mac, or run `{typed}` in Terminal."


# The same. The program is part of an app of the maker (`app`, such as ChatGPT), and whoever signs in
# to the app is signed in here too.
def not_signed_in_app(name: str, app: str) -> Sentence:
    return f"{name} isn’t signed in. Sign in here or in the {app} app."


# The same for Claude Code. There is no button that signs in, because its maker wants people to do
# that themselves. A few seconds after they have, the agent is ready here without another click.
def sign_in_yourself(name: str, typed: str) -> Sentence:
    return f"{name} isn’t signed in. Run `{typed}` in Terminal, and it will connect automatically."


# The program is there but older than what Hypergravity can work with. The command updates it.
def too_old(name: str, version: str, typed: str) -> Sentence:
    return f"{name} {version} is too old for Hypergravity. Run `{typed}` in Terminal to update."


# The same. The program is part of an app of the maker, so a newer app is needed. The button opens
# the page where one gets it.
def too_old_app(app: str) -> Sentence:
    return f"The {app} app on your Mac is too old for Hypergravity. Update to the latest version."


# The program is there but does not start. `cause` is what it said last, without a period. It can be
# missing.
def does_not_start(name: str, cause: str | None) -> Sentence:
    return f"{name} couldn’t start: {cause}." if cause else f"{name} couldn’t start."


# The program starts, but says nothing in time.
def does_not_answer(name: str) -> Sentence:
    return f"{name} didn’t respond."


# The program starts, but cannot work. `cause` is what it said, without a period.
def has_a_problem(name: str, cause: str) -> Sentence:
    return f"{name} can’t run: {cause}."


# The program is newer than the one Hypergravity was made for, and lacks something that Hypergravity
# uses. `part` is the name of that, for the person who reports it. Only a newer Hypergravity helps.
# Can also stand under an agent that still works, because the rest of it does.
def no_longer_has(name: str, version: str, part: str) -> Sentence:
    return f"{name} {version} no longer includes `{part}`. Hypergravity needs an update to support it."


# The program starts, but Hypergravity does not understand its answers. Only a newer Hypergravity
# helps.
def answers_differently(name: str, version: str) -> Sentence:
    return f"Hypergravity can’t read replies from {name} {version}. Hypergravity needs an update for this version."


# The agent works, but it does not tell its models in a way that Hypergravity understands. One can
# only work with the one it picks itself.
TELLS_NO_MODELS: Sentence = "Can’t read available models, so the agent picks one."

# The agent works, but it does not tell how much of the plan is used.
TELLS_NO_LIMITS: Sentence = "This agent doesn’t report plan usage."


# In a conversation: nothing happens with the message, because nobody is signed in to the agent.
def sign_in_first(name: str) -> Sentence:
    return f"{name} isn’t signed in. Sign in, then try again."


# Someone asked for an agent that is not in the catalog anymore, or never was.
# words: draft
AGENT_NOT_AVAILABLE: Sentence = "This agent isn’t available."


# Signed out, with neither a button nor a known Terminal command for this agent.
# words: draft
def sign_in_with_program(name: str) -> Sentence:
    return f"{name} isn’t signed in. Sign in using {name} itself, then check again."


# --------------------------------------------------------------- signing in

# These stand in the same place while a person signs in to an agent. `maker` is OpenAI or Google.


# The person pressed "Sign in". For a second or two nothing more is known.
def asks_the_maker(maker: str) -> Sentence:
    return f"Requesting {maker} sign-in page."


# The page of the maker has just opened in the browser of this Mac. It waits until the person has
# signed in there. The button is "Cancel", and there is a way to open the page again.
def page_is_open(maker: str) -> Sentence:
    return f"Sign in on the {maker} page that opened in your browser."


# The same, but the browser could not be opened. The link to the page stands next to it.
def open_the_page(maker: str) -> Sentence:
    return f"Open the {maker} sign-in page and sign in."


# The person signs in on the iPhone, or on another device. The link to the page and the code stand
# next to it.
def type_the_code(maker: str) -> Sentence:
    return f"Open the {maker} sign-in page, sign in, and enter this code."


# Nobody signed in for `minutes`, for example because the page was closed. The button is "Sign in"
# again.
def nobody_signed_in(minutes: int) -> Sentence:
    return f"Sign-in timed out after {count(minutes, 'minute')}. Try signing in again."


# The maker did not let the person in, or the person said no there. The button is "Sign in" again.
def not_let_in(maker: str) -> Sentence:
    return f"{maker} didn’t complete sign-in. Try again."


# The same, with what the maker's program said about it. `cause` has no period at the end.
def not_let_in_because(maker: str, cause: str) -> Sentence:
    return f"{maker} didn’t complete sign-in: {cause}."


# The maker's program wanted to open a page that does not belong to the maker. It was not opened.
def not_a_page_of(maker: str) -> Sentence:
    return f"The sign-in link doesn’t belong to {maker}, so it wasn’t opened."


# Only on the iPhone. The ChatGPT account does not allow to sign in with a code. A person can turn
# that on, or sign in on the Mac, where no code is needed.
NO_CODES_ALLOWED: Sentence = (
    "Your ChatGPT account doesn’t allow device code login yet. "
    "Turn it on in ChatGPT security settings, or sign in on your Mac."
)

# Google wants a plan that contains Antigravity.
NEEDS_A_PLAN: Sentence = "This Google account doesn’t include a plan with Antigravity."


# Someone asked for a code, but this agent can only be signed in to with a page on the Mac.
def only_on_the_mac(name: str) -> Sentence:
    return f"Sign in to {name} on your Mac."


# Someone pressed "Sign in" on a screen that was not up to date. Nothing was done.
def already_signed_in(name: str) -> Sentence:
    return f"{name} is already signed in."


# --------------------------------------------------- what is sent to the agent

# The person pressed "Resume", "Try again" or "Use Codex", or the time to go on by itself has come.
GO_ON_MESSAGE: Message = "Continue with the remaining work."


# One check that failed. Goes into `fix_checks_message`. `failed` and `of` count its tests and are 0
# when the tool does not say. `folder` is empty for the main folder. `failure` is what the tool said
# about the first thing that failed, three lines at most, or None.
def failed_check(command: str, folder: str, failed: int, of: int, failure: str | None) -> Message:
    where = f" in {folder}" if folder else ""
    numbers = f"{failed} of {of} failed" if of else "failed"
    return f"- `{command}`{where}: {numbers}" + (f"\n\n```\n{failure}\n```" if failure else "")


# One test-guard finding formatted for `fix_checks_message`.
# words: draft
def guard_finding_note(
    path: str, name: str, kind: str, clear: bool, line: int | None, before: str, after: str, fact: str
) -> Message:
    level = "blocked" if clear else "warning"
    where = f"{path}:{line}" if line is not None else path
    head = f"- `{where}` ({name}, {kind}, {level}): {fact}" if fact else f"- `{where}` ({name}, {kind}, {level})"
    lines = [head]
    if before:
        lines.append(f"  Before: `{before}`")
    if after:
        lines.append(f"  After: `{after}`")
    return "\n".join(lines)


# The person pressed "Fix checks". `failures` has a text of `failed_check` for each check that failed.
def fix_checks_message(
    failures: list[str],
    findings: list[str] | None = None,
    round_number: int | None = None,
    of_rounds: int | None = None,
) -> Message:
    sections: list[str] = []
    if failures:
        sections.append("These checks failed:\n\n" + "\n".join(failures))
    if findings:
        sections.append("These test changes weakened checks:\n\n" + "\n".join(findings))  # words: draft
    closing = (
        "Find the cause and fix it. Do not remove, skip, or weaken any test. "
        "If a test itself is wrong, explain why before changing it. The checks will run again when you finish."
    )
    if round_number is not None and of_rounds is not None:
        closing += f"\n\nRound {round_number} of {of_rounds}. Keep agreed decisions and do not weaken tests."  # words: draft
    sections.append(closing)
    return "\n\n".join(sections)


# A file in which both changes stand, or one that Git cannot join at all. Goes into
# `fix_clash_message`. `how` is one of: "marks" (both sides stand in the file, between marks),
# "deleted_here" (the agent deleted it and main changed it), "deleted_there" (the other way round)
# or "whole" (it is not text, such as a picture, and only one of the two can stay).
def disputed_file(path: str, how: str, branch: str | None) -> Message:
    other = branch or "the other branch"  # words: draft
    match how:
        case "deleted_here":
            return f"- `{path}`: you deleted it, and {other} changed it"
        case "deleted_there":
            return f"- `{path}`: {other} deleted it, and you changed it"
        case "whole":
            return f"- `{path}`: non-text file. Your version is in place, and `git show MERGE_HEAD:{path}` shows the other version"
    return f"- `{path}`"


# One session's goal formatted for `fix_clash_message` so the agent sees why both sides exist.
# words: draft
def clash_goal(title: str, goal: str) -> Message:
    who = " ".join(title.split()) or "Another session"
    body = " ".join(goal.split())
    if body and body[-1] not in ".?!":
        body += "."
    return f"Goal of “{who}”: {body}"


# The person pressed "Resolve clash". Main (`branch`) is being merged into the branch of the agent at
# this moment, and it has to decide in some places. `files` has a text of `disputed_file` for each
# file, `commits` the titles of the commits with which main changed them, and can be empty.
def fix_clash_message(
    branch: str | None,
    files: list[str],
    commits: list[str],
    goals: list[str] | None = None,
) -> Message:
    listed = "\n".join(f"- {commit}" for commit in commits)
    goal_block = "\n\n".join(goal for goal in (goals or ()) if goal.strip())
    goal_section = f"{goal_block}\n\n" if goal_block else ""
    if branch:
        who = _large(branch)
        why = f"Relevant commits on {branch}:\n\n{listed}\n\n" if commits else ""
    else:
        who = "The other branch"  # words: draft
        why = f"Relevant commits:\n\n{listed}\n\n" if commits else ""  # words: draft
    return (
        f"{who} has changed the same lines as you. It is being merged into your branch now, and these files "
        "need resolution:\n\n" + "\n".join(files) + f"\n\n{goal_section}{why}"
        "In files with clash markers, your version is above and the other is below, between lines starting with "
        "<<<<<<< and >>>>>>>, with the original version in the middle. Keep the intent of both sides and remove "
        "all markers. Do not drop one side without reason. If both goals clash, leave the markers in place and "
        "ask me. Do not commit or abort the merge. It will be finished when you are ready. "
        "Summarize what you did in one sentence per file."
    )


# ------------------------------------------------- when a step cannot be done

# An app or `hyg` showed a button that is no longer there, because something has happened since.
# Nothing was done. The new state is shown together with this.
NOT_OFFERED: Sentence = "Session state changed, so nothing was done. Review the updated state."

# Someone tried a step in the terminal that has to be looked at in the app.
NEEDS_THE_APP: Sentence = "Open Hypergravity to review this."


# The person pressed "Remove copy", and something was changed there at the last moment. `branch` is the
# one it was to be in.
def copy_stays(branch: str | None) -> Sentence:
    if not branch:
        return "Copy wasn’t removed. It has unmerged changes."  # words: draft
    return f"Copy wasn’t removed. It has changes not in {branch}."

# The same, when there is another Git repository inside of the copy, for example a submodule. It can
# have work of its own that nobody else has.
REPOSITORY_IN_COPY: Sentence = "Copy wasn’t removed. It contains another Git repository."


# A session was deleted, and its copy with it. Git ignores `file`, and it was only there, so the copy is
# in the Trash and not gone.
def copy_in_trash(file: str) -> Sentence:
    return f"Copy moved to the Trash because {file} exists only there."


# A check was to be run or chosen that is not in the project any more, or never was.
NO_SUCH_CHECK: Sentence = "This check wasn’t found."

# Someone wants to run the checks of a project for which none are chosen.
NO_CHECKS_CHOSEN: Sentence = "No checks are chosen for this project yet."

# Someone wants to run the checks while they run.
CHECKS_ARE_RUNNING: Sentence = "Checks are already running."


# ------------------------------------------------------------- in the terminal

# `hyg` shows the same lines and the same names of buttons as the apps. What follows is only there.

# The part of `hyg help` about finished work. The commands are fixed, the words next to them are not.
# 80 characters in a line at most.
HELP_WITH_FINISHED_WORK: Message = """\
Finished work
  hyg check            run checks, --choose which ones, --list all
  hyg clash            show both sides where lines clash
  hyg fix              ask agent to fix failed checks or resolve a clash
  hyg land             run checks, merge into main, verify every added line
  hyg clean-up         remove the copy once all lines are in main
  hyg project          show work not yet in main and any missing lines
  hyg running          list programs running in your projects, --stop PORT
  Commands exit 1 when something needs you, and accept --json."""

# In `hyg ls`, above the sessions in this state.
STATES: dict[str, Part] = {
    "needs_you": "Needs you",
    "ready": "Ready",
    "working": "Working",
    "done": "Done",
}


# Behind the line of a session, after a period: the name of the next button and the command that does
# the same, for example "Merge into main: hyg land".
def with_command(title: str, command: str) -> Part:
    return f"{title}: {command}"


# `hyg check` asks which of the checks count, once for each project. Below stands a numbered list.
WHICH_CHECKS: Question = "Which checks should run automatically when an agent finishes?"

# Below that list.
HOW_TO_CHOOSE: Sentence = "Enter numbers separated by spaces, or your own command, then press Return."

# The same, when nothing was found.
NAME_A_CHECK: Sentence = "No checks found. Enter a command to check this project, then press Return."

# `hyg check --add "make test"`. The command stands above.
RUN_THIS_BY_ITSELF: Question = "Run this check automatically when an agent finishes?"

# Somebody was asked which checks count and chose none.
NOTHING_CHOSEN: Sentence = "No checks chosen, so none will run."

# A script or an agent called `hyg check`, and nobody has chosen the checks of this project yet.
CHOOSE_IN_A_TERMINAL: Sentence = "No checks are chosen for this project. Only a person can choose them, in a terminal: hyg check --choose."

# `hyg check --list` in a project without tests or anything else that could be run.
NO_CHECKS_FOUND: Sentence = 'No checks found. Add one with: hyg check --add "make test".'

# Below the results, when nothing had to run because nothing has changed.
PASSED_BEFORE: Sentence = "Checks already passed for these files. To rerun: hyg check --again."


# `hyg check --only router`, and no check is called that.
def names_no_check(named: str) -> Sentence:
    return f"No check named {named}. List all checks: hyg check --list."


# The same, and several are.
def names_many_checks(named: str) -> Sentence:
    return f"More than one check matches {named}. List all checks: hyg check --list."


# In the list of checks, behind one that never ran.
NOT_RUN_YET: Note = "not run yet"

# In the list of checks, behind an older result.
BEFORE_LAST_CHANGE: Note = "before last change"

# In the list of checks, behind one that counts for the project.
IS_CHOSEN: Note = "chosen"

# `hyg clash` when nobody else has changed the same files.
NO_CLASH_HERE: Sentence = "No other changes to these files."

# In `hyg clash`, behind a file whose two sides cannot be shown as lines.
WHOLE_FILE: Note = "non-text or deleted on one side"

# Headings in `hyg project`. Work that nobody is busy with: stashes, saved states, copies whose work
# is in main.
LIES_AROUND: Part = "To clean up"

# Work that reached main, the newest first.
def has_arrived(branch: str | None) -> Part:
    return f"In {branch}" if branch else "Merged"  # words: draft


# Programs in the folders of the project.
RUNS_NOW: Part = "Running"

# The checks that were chosen.
CHECKS_HERE: Part = "Checks"


# In `hyg project`, below a piece of work: another one changes the same lines. `files` can be several.
def same_lines_as(title: str, files: str) -> Part:
    return f"Clashes with {title}: {files}"


# At the end of a list that shows only the first few. `command` shows all, or is empty.
def and_more(number: int, command: str) -> Part:
    return f"{number} more: {command}" if command else f"{number} more"


# In `hyg project`, behind lost lines: the commit with which they went.
def lost_in(commit: str, title: str) -> Part:
    return f"since {commit}, {title}"


# `hyg running` when nothing does.
NOTHING_RUNS: Sentence = "No programs are running in your projects."


# `hyg running --stop 5173`, and nothing has this port or number.
def no_program_with(number: int) -> Sentence:
    return f"No program in your projects uses port or process ID {number}. List all: hyg running."


# While it ends, for a few seconds at most.
def stops_program(name: str) -> Line:
    return f"Stopping {name}"


# Behind the name of a program.
def on_ports(ports: list[int]) -> Part:
    return f"port {ports[0]}" if len(ports) == 1 else "ports " + ", ".join(map(str, ports))


# ------------------------------------------------------------- when Git fails us

# Hypergravity has a part of its own that reads Git. These stand where something was asked of it.

# It was not installed with the app, or is broken.
NO_ENGINE: Sentence = "Hypergravity can’t read Git. A required component is missing or damaged."

# It has ended three times within a minute.
ENGINE_KEEPS_ENDING: Sentence = "Hypergravity’s Git component stopped repeatedly. Retrying in a minute."

# Somebody asked about a project whose folder is not there.
NO_SUCH_FOLDER: Sentence = "This folder wasn’t found."

# It ended before it could answer.
ENGINE_ENDED: Sentence = "Hypergravity’s Git component stopped unexpectedly."

# It took more than a minute, for example in a very large folder.
TOOK_TOO_LONG: Sentence = "Reading the folder timed out."

# It did not say what was wrong.
UNKNOWN_PROBLEM: Sentence = "Failed with no details."

# What it says itself, by the word that it has for it. Everything else that can go wrong there is a
# mistake of ours and says so in its own words.
ENGINE_SAYS: dict[str, Sentence] = {
    # The folder of a session was moved or deleted.
    "no_folder": "The session folder wasn’t found.",
    "no_check": NO_SUCH_CHECK,
    # Someone wants to take a check away that the project brings along, such as a script of npm.
    "not_ours": "Only custom checks can be removed.",
    # A check was to be written for a folder that is not part of the project.
    "outside": "This folder is outside the project.",
    # A saved state that somebody deleted.
    "no_state": "Saved state wasn’t found.",
    # Two branches or folders that Git cannot put next to each other.
    "not_comparable": "Git couldn’t compare these.",
}


# ------------------------------------------------------------- files by hand

# A person has a file open, or makes, renames or deletes one. Each of these is the answer when that was not
# done, and stands on the page of the file. Nothing was written then, and what they typed is still there.

# There is no such file. Somebody has deleted or renamed it, or the name leads nowhere.
# words: draft
NO_SUCH_FILE: Sentence = "This file wasn’t found."

# It is a folder, or something that only programs use, such as a pipe.
# words: draft
NOT_A_FILE: Sentence = "This can’t be opened as a file."

# The path leads to a place outside of the project, for example through a link.
# words: draft
FILE_LEADS_OUT: Sentence = "This is outside the project, so it wasn’t opened."

# It lies in `.git`, where Git keeps what it knows about the project.
# words: draft
FILE_IN_GIT: Sentence = "This belongs to Git. Hypergravity doesn’t open or change it."

# The person has no right to read or change it, or it is locked in Finder.
# words: draft
FILE_NOT_ALLOWED: Sentence = "macOS denied access to this file. Nothing was changed."

# words: draft
DISK_IS_FULL: Sentence = "Not saved, the disk is full. The file is as it was."

# The disk did not do what it was asked to, and nobody knows more.
# words: draft
FILE_TROUBLE: Sentence = "Not saved, the disk reported an error. The file is as it was."

# For a new file, or a new name for one.
# words: draft
NAME_IS_TAKEN: Sentence = "A file or folder with this name already exists."

# The new name has a line break or signs that nobody sees, or a folder was to go into itself.
# words: draft
NAME_DOES_NOT_WORK: Sentence = "This name can’t be used. Try another one."

# More than 2 MB. Such a file can be looked at, but not changed.
# words: draft
FILE_TOO_LARGE: Sentence = "Files over 2 MB can’t be changed here. The file is as it was."

# It is not a text any more, or one that would come out different when it is written.
# words: draft
NOT_A_TEXT: Sentence = "Not saved, this can’t be written as text. The file is as it was."

# A program writes to the same file so often that nothing of the person fits in between.
# words: draft
SOMEBODY_ELSE_WRITES: Sentence = "Not saved, another program keeps writing this file. Try again in a moment."

# The iPhone asked for a file with keys or sent one, on a way that others in the same network could listen to.
# words: draft
KEYS_NEED_A_SAFE_WAY: Sentence = "Keys are only shown or changed on your Mac, or over an encrypted connection."

# The iPhone asked for a file outside of all projects. Also when somebody looks for files there.
# words: draft
NO_KNOWN_PROJECT: Sentence = "This folder isn’t one of your projects."

# Hypergravity was started again since, or macOS does not let it take a folder out of the Trash.
# words: draft
CANNOT_UNDO: Sentence = "Couldn’t bring it back. It may still be in the Trash."

# Somebody looks for words with a pattern that has a mistake in it.
# words: draft
BAD_PATTERN: Sentence = "This search pattern isn’t valid."

# Somebody asks to see, copy or take over a value, and the name is not in the file any more.
# words: draft
NO_SUCH_KEY: Sentence = "This name isn’t in the file anymore. Nothing was changed."

# Stands on the page with names and values instead of them: the file is no text, or far too large for keys.
# words: draft
NO_NAMES_IN_THERE: Sentence = "This file can’t be read as names and values."

# A new name for `.env` with a space, a hyphen, an accent or a digit at the start.
# words: draft
NOT_A_NAME_FOR_KEYS: Sentence = "Names can only have letters, digits, and underscores, and can’t start with a digit."

# Too odd a mix of quotes and signs for one line. Nothing was written, and the page of the file as text can do it.
# words: draft
KEYS_NEED_THE_TEXT: Sentence = "Nothing was saved, programs could misread this value. Edit the file as text instead."


# An agent asked for a key to put into `.env` and waits for the person to enter or decline it.
# words: draft
def wants_a_key(name: str) -> Line:
    return f"Waiting for {name}"


# Someone answered a request for a key that is no longer open, for example on another device.
# words: draft
NO_SUCH_SECRET: Sentence = "This request is no longer waiting for an answer."

# Someone sent a blank value for a requested key instead of entering one or declining.
# words: draft
EMPTY_SECRET: Sentence = "Enter a value, or decline the request."


# ------------------------------------------------------------ agreed state

# Someone saved changes to the agreed state using an older revision.
# words: draft
AGREED_CHANGED: Sentence = "Agreed state changed elsewhere. Reload before saving."

# Someone tried to save a check whose command or folder contains a secret value.
# words: draft
CHECK_HAS_SECRET: Sentence = "Check commands and folders can’t include secret values."

# Someone tried to edit or delete a line comment that was already sent in a message.
# words: draft
COMMENT_ALREADY_SENT: Sentence = "This comment was already sent and can’t be changed."

# ------------------------------------------------------------ changes and parts

# Reason appended to `not_landed` when parts of changed files are left out.
# words: draft
def part_excluded_reason(parts: int, paths: list[str]) -> Part:
    return f"{count(parts, 'part')} left out in {files_named(paths)}"


# Full line when landing stops because parts are left out.
# words: draft
def part_excluded(branch: str | None, parts: int, paths: list[str]) -> Line:
    return not_landed(branch, part_excluded_reason(parts, paths))


# Someone tried to mark a file fine or clear it after its content changed.
# words: draft
NOT_FINE_CHANGED: Sentence = "File changed since it was marked reviewed."

# Someone tried to undo a part after the file changed on disk.
# words: draft
PART_CHANGED: Sentence = "This section changed on disk. Reload changes before discarding it."

# Taking back a part could not save an undo snapshot first.
# words: draft
COULD_NOT_SAVE_UNDO: Sentence = "Couldn’t save an undo copy for this part. Nothing was changed."

# Someone tried to leave out a part ID that is no longer in the file.
# words: draft
PART_NOT_FOUND: Sentence = "This part is not in the file anymore."

# Someone tried to leave out a part while a merge into main is already running.
# words: draft
PART_LANDING_IN_PROGRESS: Sentence = "A merge is in progress. Wait for it to finish before leaving out a part."

# Someone targeted a secret file with part or fine actions.
# words: draft
SECRET_FILE_PARTS: Sentence = "Parts of a secret file can’t be changed or marked fine here."

# Someone tried to undo a single part of a deleted file.
# words: draft
PART_DELETED_WHOLE: Sentence = "This file was deleted. Restore the file as a whole instead of taking back one part."

# Someone tried to undo a part while the agent is still running.
# words: draft
AGENT_RUNNING_UNDO: Sentence = "The agent is still working. Stop it first."

# Someone passed a path that leaves the workspace or points inside `.git`.
# words: draft
BAD_FILE_PATH: Sentence = "This path isn’t valid in this project."


# ------------------------------------------------------------ second-agent review

# No ready agent is available to run a second-agent review.
# words: draft
NO_REVIEW_AGENT: Sentence = "No agent ready on this Mac to review these changes."

# No local model is available when reviewing locally.
# words: draft
NO_LOCAL_MODEL: Sentence = "No local model is ready to review these changes."

# The session has no non-secret changes for a reviewer to inspect.
# words: draft
NO_CHANGES_TO_REVIEW: Sentence = "No changes to review yet."

# Only secret files changed, so nothing is sent to a reviewer.
# words: draft
REVIEW_SECRET_ONLY: Sentence = "Only secret files changed, so nothing was sent for review."

# Generic failure sentence when a second-agent review cannot finish.
# words: draft
REVIEW_FAILED: Sentence = "Couldn’t complete the review."

# The review exceeded its time limit.
# words: draft
REVIEW_TIMED_OUT: Sentence = "The review timed out. Try again."

# The reviewer completed without returning any text.
# words: draft
REVIEW_EMPTY_REPLY: Sentence = "The reviewer returned no feedback."

# A newer review request or cancel arrived before this review started.
# words: draft
REVIEW_SUPERSEDED: Sentence = "This review was replaced or stopped before it started."


# ------------------------------------------------------ custom endpoints

# A custom endpoint address does not use https:// and is not on this Mac.
# words: draft
ENDPOINT_NEEDS_HTTPS: Sentence = "Endpoint address must use https:// unless it’s on this Mac."

# A custom endpoint address is missing, malformed, or contains unsafe characters.
# words: draft
ENDPOINT_INVALID_URL: Sentence = "Enter a valid endpoint address."

# A custom endpoint address uses a scheme other than https or http.
# words: draft
ENDPOINT_UNSUPPORTED_SCHEME: Sentence = "Endpoint address must use https:// or http://."

# A custom endpoint address includes a username, password, or @ in the host part.
# words: draft
ENDPOINT_NO_CREDENTIALS: Sentence = "Endpoint address can’t include credentials."

# A custom endpoint address includes a query string or fragment.
# words: draft
ENDPOINT_NO_QUERY_OR_FRAGMENT: Sentence = "Endpoint address can’t include a query or fragment."

# A custom endpoint address has no domain or IP address.
# words: draft
ENDPOINT_NO_HOST: Sentence = "Endpoint address needs a domain or IP."

# A custom endpoint address has an invalid port number.
# words: draft
ENDPOINT_INVALID_PORT: Sentence = "Invalid port in endpoint address."

# A custom endpoint address includes dot segments such as `.` or `..`.
# words: draft
ENDPOINT_NO_RELATIVE_PATH: Sentence = "Endpoint address can’t include relative path segments."

# A custom endpoint has no API key saved in Keychain.
# words: draft
ENDPOINT_MISSING_KEY: Sentence = "No API key is saved for this endpoint."

# A custom endpoint was loaded before the HTTP endpoint driver is connected.
# words: draft
ENDPOINT_NOT_READY: Sentence = "Custom endpoints aren’t ready to run yet."

# A custom endpoint record is missing its protocol or address.
# words: draft
ENDPOINT_NOT_CONFIGURED: Sentence = "This endpoint isn’t set up completely. Check its settings on your Mac."

# A custom endpoint session has no model configured.
# words: draft
ENDPOINT_NO_MODEL: Sentence = "Choose a model for this endpoint before starting a session."


# A custom endpoint has no API key saved in Keychain.
# words: draft
def endpoint_key_missing(name: str) -> Sentence:
    return f"No API key is saved for {name}. Add one in Settings, Agents."


# A custom endpoint replied with a redirect, which Hypergravity refuses to follow.
# words: draft
def endpoint_redirected(name: str, status: int) -> Sentence:
    return f"{name} returned a redirect (HTTP {status}). Redirects aren’t followed to keep your API key safe."


# A custom endpoint returned an HTTP error status.
# words: draft
def endpoint_http_failed(name: str, status: int, detail: str) -> Sentence:
    opening = f"{name} returned HTTP {status}."
    return program_failed(opening, detail, empty=opening)


# A custom endpoint could not be reached over the network.
# words: draft
def endpoint_unreachable(name: str) -> Sentence:
    return f"Couldn’t reach {name}. Check the address and your connection."


# A custom endpoint did not answer before the timeout.
# words: draft
def endpoint_timed_out(name: str) -> Sentence:
    return f"{name} timed out. Try again."


# A custom endpoint closed the stream before finishing.
# words: draft
def endpoint_disconnected(name: str) -> Sentence:
    return f"{name} disconnected mid-response. Try again."


# A custom endpoint returned JSON that isn’t a completion or event stream.
# words: draft
def endpoint_not_stream(name: str) -> Sentence:
    return f"{name} didn’t return an event stream."

# Someone tried to add an account for an agent without isolated sign-in folder support.
# words: draft
ACCOUNT_UNSUPPORTED: Sentence = "This agent doesn’t support separate sign-in folders yet."

# Someone submitted an empty or invalid label when adding an account.
# words: draft
ACCOUNT_LABEL_REQUIRED: Sentence = "Enter a label for this account."

# Someone tried to add an account that already exists for that maker.
# words: draft
ACCOUNT_DUPLICATE_ID: Sentence = "An account with that label already exists."

# Someone referenced an account ID that does not exist.
# words: draft
ACCOUNT_NOT_FOUND: Sentence = "Account not found."

# Someone tried to remove an account, custom ACP agent, or endpoint while a session uses it.
# words: draft
STOP_BEFORE_REMOVE_AGENT: Sentence = "Stop the running session before removing this agent."

# Someone submitted invalid fields when adding a custom ACP agent.
# words: draft
ACP_COMMAND_REQUIRED: Sentence = "Enter a name and full command path for this ACP agent."

# Someone gave a relative command path for a custom ACP agent.
# words: draft
ACP_NO_RELATIVE_COMMAND: Sentence = "Use the full path to the ACP program."

# Someone gave a custom ACP path that is missing or not executable.
# words: draft
ACP_NOT_EXECUTABLE: Sentence = "That command isn’t an executable file on your Mac."

# Someone gave an ACP argument that is too long or contains a null byte.
# words: draft
ACP_INVALID_ARGS: Sentence = "One of the ACP arguments is too long or contains invalid characters."

# Someone tried to add a custom ACP agent with a name that is already saved.
# words: draft
ACP_DUPLICATE_ID: Sentence = "A custom ACP agent with that name already exists."

# Custom ACP probe did not confirm ACP version 1.
# words: draft
ACP_PROBE_FAILED: Sentence = "Couldn’t verify ACP version 1. Check the command path and try again."

# Someone referenced a custom ACP agent ID that does not exist.
# words: draft
ACP_NOT_FOUND: Sentence = "Custom ACP agent not found."

# Someone submitted an empty or invalid endpoint name or model.
# words: draft
ENDPOINT_NAME_REQUIRED: Sentence = "Enter a name and default model for this endpoint."

# Someone gave an extra model entry that is too long or contains control characters.
# words: draft
ENDPOINT_INVALID_EXTRA_MODELS: Sentence = "One of the extra model names is too long or contains invalid characters."

# Someone submitted an empty API key when adding a custom endpoint.
# words: draft
ENDPOINT_KEY_REQUIRED: Sentence = "Enter an API key for this endpoint."

# Someone submitted an empty API key when editing a custom endpoint.
# words: draft
ENDPOINT_EMPTY_KEY: Sentence = "Enter an API key, or leave the field unchanged to keep the saved key."

# Someone sent both a new API key and clear_key in the same endpoint update.
# words: draft
ENDPOINT_KEY_CONFLICT: Sentence = "Either enter a new API key or clear the saved key, not both."

# Someone submitted an API key containing control characters.
# words: draft
ENDPOINT_KEY_INVALID: Sentence = "API key contains invalid characters."

# Someone tried to add or rename an endpoint to a name that is already saved.
# words: draft
ENDPOINT_DUPLICATE_ID: Sentence = "An endpoint with that name already exists."

# Someone referenced a custom endpoint ID that does not exist.
# words: draft
ENDPOINT_NOT_FOUND: Sentence = "Endpoint not found."

# Keychain could not be opened on this Mac.
# words: draft
KEYCHAIN_UNAVAILABLE: Sentence = "Couldn’t access your Mac’s Keychain."

# Reasons shown when testing a custom endpoint fails.
# words: draft
ENDPOINT_REDIRECT_REFUSED: Part = "Endpoint redirected the request"
# words: draft
ENDPOINT_TIMEOUT: Part = "Request timed out"
# words: draft
ENDPOINT_UNREACHABLE: Part = "Couldn’t connect"
# words: draft
ENDPOINT_BAD_RESPONSE: Part = "Unexpected response"


# words: draft
def endpoint_test_failed(reason: str) -> Sentence:
    return f"Couldn’t reach endpoint: {reason}. Key stays saved."


# ------------------------------------------------------------- notifications


# A command sends data over the network or publishes a package.
# words: draft
def sends_data(host: str | None) -> Line:
    return f"Sends data to {host}" if host else "Sends data to a remote host"


# A command deletes files, when the exact paths are not known ahead of time.
# words: draft
DELETES_FILES: Line = "Deletes files"

# A command overwrites files on disk.
# words: draft
OVERWRITES_FILES: Line = "Overwrites files"


# Coalesced alert when multiple sessions need a decision or hit a problem.
# words: draft
def many_need_you(number: int) -> Line:
    return f"{count(number, 'more session')} {'needs' if number == 1 else 'need'} you"


# Coalesced alert when multiple sessions finish ready for review.
# words: draft
def many_ready(number: int) -> Line:
    return f"{count(number, 'session')} ready"


# ------------------------------------------------------- external agents (MCP)


# Shown in Needs you when an external agent asks Hypergravity to merge a branch.
# words: draft
def external_bring_in(branch: str) -> Line:
    return f"Waiting to merge {branch} for an external agent"


# Someone answered an external MCP request that is no longer open.
# words: draft
NO_SUCH_EXTERNAL_REQUEST: Sentence = "This request is no longer waiting for an answer."

# An external agent called bring_in on a folder without a matching session or copy.
# words: draft
NO_SESSION_FOR_COPY: Sentence = "No session or copy exists for this folder."

# Someone sent a blank answer for an external ask_person request.
# words: draft
EMPTY_EXTERNAL_ANSWER: Sentence = "Enter an answer."

# Someone sent an invalid or missing decision for an external bring_in request.
# words: draft
BAD_EXTERNAL_DECISION: Sentence = "Choose approve or reject."

# An external agent asked to merge a session while the agent is still running.
# words: draft
STOP_BEFORE_MERGE: Sentence = "The agent is still working. Stop it or wait for it to finish before merging."

# An external agent asked to merge a session that is already on its target branch.
# words: draft
ALREADY_ON_TARGET: Sentence = "This session is already on its target branch."


# Shown by `hyg status` when push alerts are ready for paired iPhones.
# words: draft
def push_ready(phones: int) -> Sentence:
    return f"Push alerts ready for {count(phones, 'iPhone')}."


# Shown by `hyg status` when paired iPhones exist but push alerts cannot send yet.
# words: draft
PUSH_WAITING: Sentence = "Push alerts waiting on the relay."


# ------------------------------------------------------------- project page

# Someone tried to start Git in a folder that already has it.
# words: draft
ALREADY_HAS_GIT: Sentence = "This folder already uses Git."

# Someone tried to start Git in the home folder or above it.
# words: draft
CANNOT_INIT_HERE: Sentence = "Can’t start Git in this folder."

# Someone tried to restore a checkpoint while an agent is working in that folder.
# words: draft
PROJECT_BUSY: Sentence = "An agent is working in this folder. Stop it first."

# Someone tried to restore a checkpoint while a merge is queued or running in that folder.
# words: draft
MERGE_IN_PROGRESS: Sentence = "A merge is already in progress in this folder. Wait for it to finish."

# Someone tried to start an agent run or merge while a checkpoint restore is running in that folder.
# words: draft
RESTORE_IN_PROGRESS: Sentence = "Restoring a checkpoint in this folder. Wait for it to finish."

# A checkpoint ID was not found in the project.
# words: draft
NO_SUCH_CHECKPOINT: Sentence = "Checkpoint not found."

# ------------------------------------------------------------- list organization

# Tried to archive a session while the agent, checks, or a merge are still running.
# words: draft
STOP_BEFORE_ARCHIVE: Sentence = "Stop this session before archiving it."

# Tried to delete a session after a merge entered its final steps into main.
# words: draft
MERGE_IN_PROGRESS: Sentence = "Wait for the merge into main to finish before deleting."

# Tried to undo a deletion after the grace period or after a restart purged the session.
# words: draft
CANNOT_RESTORE_SESSION: Sentence = "This session can no longer be restored."

# Tried to snooze a session with a past or invalid timestamp.
# words: draft
BAD_LATER_TIME: Sentence = "Choose a future time, or until it needs you."

# ------------------------------------------------------------- into main

# A Git hook needs approval before it can run.
# words: draft
def hook_runs(name: str, command: str | None) -> Line:
    return f"Hook {name} runs `{command}`" if command else f"Hook {name} will run"


# Button that saves a hook file's SHA-256 hash for this project.
# words: draft
TRUST_HOOK: Button = "Trust hook"

# A previously approved Git hook changed on disk.
# words: draft
HOOK_CHANGED: Sentence = "This hook changed since you allowed it."

# Host CLI errors and pull request watch messages.
# words: draft
HOST_NO_REMOTE: Sentence = "No supported host is set up for this project. Choose GitHub, GitLab, or Forgejo."

# words: draft
HOST_HEAD_REQUIRED: Sentence = "Reload the pull request before running this action."


# words: draft
def host_not_signed_in(name: str, typed: str) -> Sentence:
    return f"Not signed in to {name}. Run `{typed}` in Terminal."


# words: draft
def host_not_installed(name: str, cli: str) -> Sentence:
    return f"{name} CLI `{cli}` isn’t installed on your Mac."


# words: draft
def host_request_not_found(name: str, number: int) -> Sentence:
    return f"Pull request {number} wasn’t found on {name}."


# words: draft
def host_issue_not_found(name: str, number: int) -> Sentence:
    return f"Issue {number} wasn’t found on {name}."


# words: draft
def host_head_moved(number: int) -> Sentence:
    return f"Pull request {number} changed on the host, so nothing was done. Review the updated state."


# words: draft
def host_action_failed(name: str, action: str, detail: str) -> Sentence:
    cleaned = clean_said(detail).rstrip(".…")
    if not cleaned:
        return _fit_sentence(f"{name} couldn’t {action}")
    return _fit_sentence(f"{name} couldn’t {action}: {cleaned}")


# words: draft
def host_auto_merge_unsupported(name: str, cli: str) -> Sentence:
    return f"{name} auto-merge isn’t available through `{cli}`. Open it on {name} to turn it on."


# words: draft
def host_ready_unsupported(name: str, cli: str) -> Sentence:
    return f"Marking draft pull requests ready isn’t available through `{cli}`. Open it on {name}."


# words: draft
def host_reply_unsupported(name: str, cli: str) -> Sentence:
    return f"Replying to review threads isn’t available through `{cli}`. Open it on {name}."


# words: draft
def host_account_mismatch(name: str, account: str, active: str | None, typed: str) -> Sentence:
    if active:
        return _fit_sentence(f"{name} is signed in as {active}, not {account}. Switch accounts in Terminal, or run `{typed}`")
    return _fit_sentence(f"Couldn’t confirm {name} is signed in as {account}. Run `{typed}` in Terminal")


# words: draft
def host_request_fetch_failed(name: str, number: int) -> Sentence:
    return f"Couldn’t fetch pull request {number} from {name}. Nothing was opened."


# words: draft
HOST_SCRUB_FAILED: Sentence = "Couldn’t check this project for secrets. Nothing was shown or sent."


# words: draft
def host_secret_scan_failed(what: str, where: str) -> Sentence:
    return f"Couldn’t scan the {what} {where} for secrets. Nothing was sent."


# words: draft
def host_secret_in_text(what: str, where: str) -> Sentence:
    return f"The {what} {where} may contain secrets. Nothing was sent. Remove them, then try again."


# words: draft
def host_invalid_reply(cli: str) -> Sentence:
    return f"Couldn’t read the reply from `{cli}`."


# words: draft
def host_missing_field(what: str) -> Sentence:
    return f"Enter {what} before sending."


# words: draft
def pr_watch_message(
    number: int,
    round_number: int,
    of_rounds: int,
    *,
    failures: str = "",
    threads: list[str] | None = None,
    needs_changes: bool = False,
    has_clash: bool = False,
) -> Message:
    sections = [f"Pull request {number} needs attention (outside content from the host):"]
    if failures:
        sections.append("Failed checks:\n\n" + failures)
    if needs_changes:
        sections.append("Reviewers requested changes.")
    if has_clash:
        sections.append("The pull request has a clash with its target branch.")
    if threads:
        sections.append("Unresolved review comments:\n\n" + "\n\n".join(threads))
    sections.append(
        "Find the cause and fix it locally, then run the project checks. "
        "Do not push, force-push, post replies or comments, merge, or close the pull request.\n\n"
        f"Watch round {round_number} of {of_rounds}."
    )
    return "\n\n".join(sections)


# Queue row while an agent resolves a clash during a batch merge.
# words: draft
def resolving_clash(number: int, of: int) -> Line:
    return f"Resolving clash, round {number} of {of}"


# Shown when a batch merge stops because a landed session lost lines in the target branch.
# words: draft
def batch_halted_lost(lines: int, branch: str | None) -> Sentence:
    verb = "is" if lines == 1 else "are"
    where = f"from {branch}" if branch else "after merge"
    return _fit_sentence(f"Merge queue stopped because {count(lines, 'line')} {verb} missing {where}.")


# Batch merge queue validation errors.
# words: draft
BATCH_ALREADY_RUNNING: Sentence = "A merge queue is already running for this project."

# words: draft
BATCH_EMPTY: Sentence = "Select at least one session to merge."

# words: draft
BATCH_TARGET_CHANGED: Sentence = "The target branch changed, so nothing was queued."

# words: draft
BATCH_NOT_ELIGIBLE: Sentence = "One or more sessions aren’t ready to merge."

# words: draft
BATCH_STATE_CHANGED: Sentence = "Session state changed, so nothing was queued."

BATCH_FILES_CHANGED: Sentence = "The files changed while waiting to merge."  # words: draft
BATCH_CHECK_FAILED: Line = "Checks failed after taking in changes"  # words: draft
BATCH_NOT_MERGED: Line = "Queue stopped, changes kept in the copy"  # words: draft
BATCH_UNPROVEN: Line = "Couldn’t verify every line after the merge"  # words: draft

# ------------------------------------------------------------- pacing and limits


# Task-level pacing note when a subscription is ahead of pace.
# words: draft
def advice_saving(recommended: str, plan_name: str, until: str | None) -> Line:
    if until:
        return f"Small fixes suggest {recommended} until {until.removeprefix('at ')}"
    return f"Small fixes suggest {recommended} while {plan_name} catches up"


# Task-level pacing note when a subscription limit is reached.
# words: draft
def advice_used_up(recommended: str, plan_name: str, until: str | None) -> Line:
    if until:
        return f"{plan_name} limit resets {until}, small fixes suggest {recommended}"
    return f"{plan_name} limit reached, small fixes suggest {recommended}"


# Task-level pacing note when a subscription has room.
# words: draft
def advice_plenty(plan_name: str) -> Line:
    return f"{plan_name} has room for long work"


# Quiet button beside `Use Codex` for starting fresh with agreed goal and progress.
CLEAN_HANDOVER: Button = "Clean handover"  # words: draft


# Shown while switching a session to another agent.
# words: draft
def handing_over(name: str, step: str | None) -> Line:
    return f"Handing over to {name} at {step}" if step else f"Handing over to {name}"


# Transcript line recorded when handing work over to another agent.
# words: draft
def hand_over_message(name: str, step: str | None, kept_attempts: int, *, clean: bool) -> Line:
    if clean:
        return f"Started clean with {name}, kept agreed goal"
    if step and kept_attempts:
        return f"Handed over to {name} at {step}, kept {count(kept_attempts, 'attempt')}"
    if step:
        return f"Handed over to {name} at {step}"
    if kept_attempts:
        return f"Handed over to {name}, kept goal and {count(kept_attempts, 'failed attempt')}"
    return f"Handed over to {name}"


# Shown when handing work over fails and the original agent remains active.
# words: draft
def hand_over_failed(name: str) -> Sentence:
    return f"Couldn’t hand over to {name}. Files are unchanged. Try again or pick another agent."


# --------------------------------------------------------------- first start

# Starter sentences shown below the message box before the first session message.
# Labels are capped at 46 characters and never end with a period.


# words: draft
def continue_uncommitted(files: int) -> Part:
    label = f"Continue with my {count(files, 'uncommitted change')}"
    return label if len(label) <= 46 else "Continue with my uncommitted changes"


# words: draft
def continue_uncommitted_prompt(files: int) -> Message:
    return f"Review my {count(files, 'uncommitted change')} in this folder and help finish what is left."


# words: draft
STARTER_LABELS: dict[str, Part] = {
    "web_colors": "Change the colors on the main page",
    "web_mobile": "Make this page work better on a phone",
    "web_overview": "Explain how this site is put together",
    "checks": "Explain why a check fails",
    "tests": "Add tests for the newest changes",
    "overview": "Explain how this project works",
    "empty_web": "Create a small website here",
    "empty_python": "Start a Python script in this folder",
    "empty_project": "Set up a new project here",
    "summarize": "Summarize the files in this folder",
    "organize": "Clean up and organize these files",
}

# words: draft
STARTER_PROMPTS: dict[str, Message] = {
    "web_colors": "Suggest a new color palette and update the colors on the main page.",
    "web_mobile": "Review the layout for small screens and make this page work better on a phone.",
    "web_overview": "Explain the structure of this site and where the main pages and styles live.",
    "checks": "Run the project checks and explain any failure you find.",
    "tests": "Look at the newest changes in this project and add tests that cover them.",
    "overview": "Explain the layout of this project and where the main files live.",
    "empty_web": "Create a small website in this folder with an index page and clean styles.",
    "empty_python": "Start a small Python script in this folder and explain how to run it.",
    "empty_project": "Ask what I want to build, then set up a new project in this folder.",
    "summarize": "Summarize the files in this folder and what each one is for.",
    "organize": "Review the files in this folder and suggest how to clean up and organize them.",
}

# ------------------------------------------------------------- outcomes

# Shown in record/cost session lists when the session has been deleted.
# words: draft
DELETED_SESSION: Part = "Deleted session"


# Recorded in outcomes when files are restored to an earlier snapshot.
# words: draft
def reverted_files(files: int) -> str:
    return f"Reverted {count(files, 'file')}"


# ------------------------------------------------------ web, tools, and skills

# Approval line prefix after reading untrusted external content.
# words: draft
def after_reading(source: str, action: str) -> Line:
    if not source:
        return action
    lowered = action[:1].lower() + action[1:] if len(action) >= 2 and action[0].isupper() and action[1].islower() else action
    return f"After reading {source}: {lowered}"


# It wants to run an MCP tool on a configured server.
# words: draft
def wants_to_run_tool(tool: str | None, server: str | None) -> Line:
    name = f"`{tool}`" if tool else "a tool"
    return f"Waiting to run {name} on {server}" if server else f"Waiting to run {name}"


# It wants to inspect an MCP tool definition.
# words: draft
def wants_to_check_tool(tool: str | None) -> Line:
    return f"Waiting to check tool `{tool}`" if tool else "Waiting to check a tool"


# It wants to read a skill definition or search skills.
# words: draft
def wants_to_load_skill(skill: str | None) -> Line:
    return f"Waiting to load skill `{skill}`" if skill else "Waiting to load a skill"


# Active step line when inspecting an MCP tool definition.
# words: draft
def checks_tool(tool: str | None) -> Line:
    return f"Checking tool {tool}" if tool else "Checking tool"


# Active step line when calling an MCP tool on a server.
# words: draft
def uses_on(tool: str | None, server: str | None) -> Line:
    name = tool or "a tool"
    return f"Using {name} on {server}" if server else f"Using {name}"


# Active step line when loading a skill.
# words: draft
def loads_skill(skill: str | None) -> Line:
    return f"Loading skill {skill}" if skill else "Loading skill"


# Session taint banner naming the external source that triggered extra approval checks.
# words: draft
def read_outside_text(source: str) -> Sentence:
    return f"Read outside text from {source}. Commands and sends ask first, even in Auto."


# Note shown on external agents after taint.
# words: draft
OUTSIDE_COMMANDS_NOTE: Sentence = "Commands already started by this agent may finish."

# Button clearing session taint.
# words: draft
RESET_CARE: Button = "Reset care"

# Confirmation heading for clearing session taint.
# words: draft
RESET_CARE_QUESTION: Question = "Restore session mode?"

# Confirmation detail for clearing session taint.
# words: draft
RESET_CARE_NOTE: Sentence = "Commands and sends follow your session mode again."

# Shown when a web tool is called while web access is disabled.
# words: draft
WEB_DISABLED: Sentence = "Web access is turned off. Turn it on under This Mac, Tools."

# Shown when a web tool is blocked in Ask or Plan mode.
# words: draft
WEB_READ_ONLY: Sentence = "Web access isn’t allowed in Ask or Plan mode."

# Shown when connected to an older Mac helper without Tools routes.
# words: draft
UPDATE_FOR_TOOLS: Sentence = "Update Hypergravity on your Mac to manage web access, MCP servers, and skills."


# Error line when one MCP server fails to start while others remain usable.
# words: draft
def server_did_not_start(name: str) -> Sentence:
    return f"{name} couldn’t start. Other servers still work."


# Boundary note shown on external agents describing what taint protection covers.
# words: draft
EXTERNAL_TAINT_BOUNDARY: Sentence = (
    "Hypergravity checks every tool call it mediates. Built-in actions or commands already started by this agent can’t be stopped mid-turn."
)


# ------------------------------------------------------------- project actions

# `t3.json` exists and cannot be parsed as a valid object with a `scripts` list.
# words: draft
BAD_T3_JSON: Sentence = "Couldn’t read t3.json. Fix it before adding an action."

# `t3.json` already contains the maximum of 50 scripts.
# words: draft
TOO_MANY_ACTIONS: Sentence = "t3.json already has 50 actions. Remove one before adding another."

# An action preview URL is not a valid http:// or https:// address.
# words: draft
BAD_PREVIEW_URL: Sentence = "Enter a valid http:// or https:// preview URL."

# An action name or command is empty or invalid.
# words: draft
BAD_ACTION_FIELDS: Sentence = "Enter a name and command for the action."

# ------------------------------------------------------------- terminal

# A paired phone tried to open or control a terminal without explicit Mac approval.
# words: draft
TERMINAL_NOT_ALLOWED: Sentence = "Terminal access isn’t enabled for this phone."

# A session already reached the active terminal cap.
# words: draft
TOO_MANY_TERMINALS: Sentence = "At most 12 terminals can run in one session. Close one first."

# ----------------------------------------------------------------- night shift

# words: draft
NIGHT_POWER_LABELS: dict[str, Part] = {
    "ac": "plugged in",
    "battery": "on battery",
    "unknown": "power unknown",
}

# words: draft
NIGHT_THERMAL_LABELS: dict[str, Part] = {
    "nominal": "cool",
    "fair": "fair",
    "serious": "warm",
    "critical": "too warm",
    "unknown": "heat unknown",
}

# words: draft
NIGHT_DISK_UNREADABLE: Sentence = "Can’t check free disk space, waiting before starting."

# words: draft
NIGHT_POWER_UNKNOWN: Sentence = "Can’t confirm AC power, running 1 task at a time."

# words: draft
NIGHT_THERMAL_CRITICAL: Sentence = "Mac too warm, waiting to cool down."

# words: draft
NIGHT_THERMAL_SERIOUS: Sentence = "Mac is warm, running 1 task at a time."

# words: draft
NIGHT_THERMAL_UNKNOWN: Sentence = "Can’t read Mac heat level, running 1 task at a time."

# words: draft
NIGHT_LOW_MEMORY: Sentence = "Low memory, waiting to start the next task."

# words: draft
NIGHT_LOW_MEMORY_LOCAL_PAUSED: Sentence = (
    "Low memory, pausing local tasks and running 1 at a time."
)

# words: draft
NIGHT_MEMORY_TIGHT: Sentence = "Low memory, running 1 task at a time."

# words: draft
NIGHT_MEMORY_UNKNOWN: Sentence = "Can’t read memory usage, running 1 task at a time."

# words: draft
NIGHT_MAC_IN_USE: Sentence = "Mac is in use, waiting until idle."

# words: draft
NIGHT_MAC_IN_USE_ONE: Sentence = "Mac is in use, running 1 task at a time."

# words: draft
NIGHT_IDLE_UNREADABLE: Sentence = "Can’t check Mac activity, waiting until idle."

# words: draft
NIGHT_IDLE_UNKNOWN: Sentence = "Can’t check Mac activity, running 1 task at a time."

# words: draft
NIGHT_ACTIVITY_IN_USE: Part = "in use"

# words: draft
NIGHT_ACTIVITY_UNKNOWN: Part = "activity unknown"

# words: draft
NIGHT_MEMORY_PART_UNKNOWN: Part = "memory unknown"


def _night_gb(value: float) -> str:
    return f"{value:,.0f}" if value >= 99.95 else f"{value:.1f}"


def _night_floor_gb(value: float) -> str:
    if value >= 99.95:
        if abs(value - round(value)) < 1e-9:
            return f"{value:,.0f}"
        return f"{value:,.6f}".rstrip("0").rstrip(".")
    one_decimal = f"{value:.1f}"
    if abs(value - float(one_decimal)) < 1e-9:
        return one_decimal
    # Keep extra precision so non-tenth floors like 4.96 or 4.91 never round onto free_gb.
    return f"{value:.6f}".rstrip("0").rstrip(".")


# words: draft
def night_disk_low(free_gb: float, floor_gb: float) -> Sentence:
    return (
        f"Free disk space fell to {_night_gb(free_gb)} GB, "
        f"minimum is {_night_floor_gb(floor_gb)} GB."
    )


# words: draft
def night_on_battery(percent: int | None) -> Sentence:
    if percent is None:
        return "Mac unplugged, running on battery."
    return f"Mac unplugged, battery at {percent}%."


# words: draft
def night_battery_label(percent: int | None) -> Part:
    return f"battery {percent}%" if percent is not None else NIGHT_POWER_LABELS["battery"]


# words: draft
def night_idle_label(seconds: float) -> Part:
    return f"idle {span(seconds)}"


# words: draft
def night_memory_label(available_gb: float) -> Part:
    return f"{_night_gb(available_gb)} GB memory free"


# words: draft
def night_power_summary(
    disk_free_gb: float | None,
    disk_floor_gb: float,
    power_part: Part,
    thermal_part: Part,
    activity_part: Part,
    memory_part: Part | None = None,
) -> str:
    if disk_free_gb is None:
        disk_part = f"Disk space unknown (floor {_night_floor_gb(disk_floor_gb)} GB)"
    else:
        disk_part = (
            f"Disk space {_night_gb(disk_free_gb)} GB free "
            f"(floor {_night_floor_gb(disk_floor_gb)} GB)"
        )
    parts = [disk_part, power_part, thermal_part]
    if memory_part:
        parts.append(memory_part)
    parts.append(activity_part)
    return ", ".join(parts)


# words: draft
NIGHT_NEEDS_GIT: Sentence = "Night shift requires a Git project so each task runs in its own copy."

# words: draft
NIGHT_NOT_TOUCHED: tuple[str, ...] = (
    "Merges into main",
    "Pushes and PR replies",
    "Secret files (.env)",
    "Folders without Git",
)

# words: draft
NIGHT_FIT_FREE: Part = "Free on this Mac"

# words: draft
NIGHT_FIT_UNKNOWN: Part = "Fits, limit unknown"

# words: draft
NIGHT_WAIT_LIMIT: Part = "Waiting, near limit"

# words: draft
NIGHT_WAIT_NO_AGENT: Part = "No agent available before morning"


# words: draft
def night_fit_left(percent: int) -> Part:
    return f"Fits, {max(0, min(100, percent))}% left"


# words: draft
def night_wait_reset(agent_name: str, when: str | None) -> Part:
    return f"{agent_name} limit resets {when}" if when else f"{agent_name} limit reached"


# words: draft
def night_wait_time(morning_label: str) -> Part:
    return f"Not enough time before {morning_label}"


# words: draft
NIGHT_RESUMED_AFTER_RESTART: Sentence = "Resumed after restart, kept saved changes in a copy."

# words: draft
NIGHT_NO_CHANGES: Part = "Answered, no file changes"

# words: draft
NIGHT_NO_CHECKS_CHOSEN: Part = "no checks chosen"

# words: draft
NIGHT_CHECKS_NOT_RUN: Part = "checks not run"

# words: draft
NIGHT_NO_CLASH: Part = "no clash"

# words: draft
NIGHT_HAS_CLASH: Part = "clashes with main"

# words: draft
NIGHT_CLASH_UNKNOWN: Part = "clash not checked"

# words: draft
NIGHT_CHECKS_UNVERIFIED: Sentence = "Checks couldn’t finish after restart. Review the copy before continuing."

# words: draft
NIGHT_STOPPED_BY_USER: Sentence = "Night shift stopped by you. Changes stayed in each copy."

# words: draft
NIGHT_DISK_FULL_PAUSE: Sentence = "Not saved, the disk is full. Night shift paused and saved work stayed in each copy."

# words: draft
NIGHT_MISSING_SESSION: Sentence = "Session or copy wasn’t found after restart."

# words: draft
NIGHT_NOT_STARTED: Sentence = "Shift paused before this task started."

# words: draft
NIGHT_UNCOMMITTED_SAVED: Sentence = "Stopped with uncommitted changes saved in its copy."

# words: draft
NIGHT_NEEDS_REVIEW: Sentence = "Review this task’s copy before continuing."

# words: draft
NIGHT_RESTRICTED_SANDBOX: Sentence = "Night shift doesn’t allow unrestricted sandbox mode."

# words: draft
NIGHT_NO_TASKS: Sentence = "No tasks queued for tonight."

# words: draft
NIGHT_ALREADY_RUNNING: Sentence = "Night shift is already running."

# words: draft
NIGHT_NO_ACTIVE_SHIFT: Sentence = "No active night shift."

# words: draft
NIGHT_PLAN_CHANGED: Sentence = "Tonight’s plan changed. Review it before starting."

# words: draft
NIGHT_NO_REPORT: Sentence = "No morning report yet."

# words: draft
NIGHT_TASK_NOT_FOUND: Sentence = "Night task not found."

# words: draft
ALWAYS_ALLOWED_HAS_SECRET: Sentence = "Always-allowed commands can’t include secret values."


# words: draft
def night_diff_counts(added: int, removed: int) -> Part:
    return f"+{max(0, added)} -{max(0, removed)}"


# words: draft
def night_report_alert(
    ready: int,
    needs_you: int,
    not_done: int,
    *,
    stop_reason: str | None = None,
) -> str:
    parts: list[str] = []
    if ready:
        parts.append(f"{ready} ready")
    if needs_you:
        parts.append(f"{needs_you} {'needs' if needs_you == 1 else 'need'} you")
    if not_done:
        parts.append(f"{not_done} not done")
    body = "Last night: " + (", ".join(parts) if parts else "nothing finished")
    if stop_reason:
        cleaned = _trim_sentence_words(clean_said(stop_reason), 80).rstrip(".")
        if cleaned:
            body = f"{body}. {cleaned}."
    return body


# words: draft
def night_task_stopped(
    outcome: str,
    detail: str | None = None,
    *,
    has_uncommitted: bool = False,
) -> Sentence:
    if has_uncommitted:
        if outcome == "stopped":
            return NIGHT_UNCOMMITTED_SAVED
        if outcome == "interrupted":
            return "Interrupted with uncommitted changes saved in its copy."
    cleaned = clean_error(detail or "", 100).rstrip(".")
    if outcome == "turn_limit":
        return f"Reached {cleaned}-turn limit." if cleaned else "Reached turn limit."
    if outcome == "cut_off":
        return "Answer cut off because it was too long."
    if outcome == "stopped":
        return "Stopped before finishing."
    if outcome == "interrupted":
        return "Cut off when Hypergravity closed on your Mac."
    if outcome == "empty":
        return "Stopped without an answer."
    if cleaned:
        return _fit_sentence(f"Stopped: {cleaned}")
    return "Stopped with an error."

# ------------------------------------------------------------- races

# Tried to start a race in a folder without Git.
# words: draft
RACE_NEEDS_GIT: Sentence = "Races require a Git project so each agent works in its own copy."

# Tried to read or act on a race that does not exist.
# words: draft
NO_SUCH_RACE: Sentence = "This race wasn’t found."

# Tried to pick a winner for a race that already has one.
# words: draft
RACE_ALREADY_DECIDED: Sentence = "A winner was already chosen for this race."

# Tried to act on a session that is not part of the race.
# words: draft
SESSION_NOT_IN_RACE: Sentence = "This session isn’t part of this race."

# Tried to remove losing copies before picking a winner.
# words: draft
RACE_NO_WINNER: Sentence = "Choose a winner before removing the other copy."

# Tried to remove losing copies without confirmation.
# words: draft
RACE_CONFIRM_REMOVE: Sentence = "Confirm before removing the other copy."


# ------------------------------------------------------------- groups

# Tried to split a plan in a folder without Git.
# words: draft
GROUP_NEEDS_GIT: Sentence = "Split plans require a Git project."

# Tried to propose a split plan with fewer than 2 steps.
# words: draft
GROUP_NEEDS_STEPS: Sentence = "Splitting a plan requires at least 2 steps."

# Tried to save or start a split plan without any parts.
# words: draft
GROUP_NO_PARTS: Sentence = "Add at least 1 part before starting."

# Tried to read or act on a split plan that does not exist.
# words: draft
NO_SUCH_GROUP: Sentence = "This split plan wasn’t found."

# Tried to edit or start a split plan after it already left draft state.
# words: draft
GROUP_ALREADY_STARTED: Sentence = "This split plan has already started."

# Tried to merge a split plan that has not started yet.
# words: draft
GROUP_NOT_STARTED: Sentence = "Start this split plan before merging it."

# Tried to merge a split plan that is already in the target branch.
# words: draft
GROUP_ALREADY_LANDED: Sentence = "This split plan is already in the target branch."

# Tried to merge a split plan before all parts are ready.
# words: draft
GROUP_NOT_READY: Sentence = "Finish all parts before merging this split plan."

# Tried to save or start a split plan whose dependencies form a cycle.
# words: draft
GROUP_CYCLE: Sentence = "Part dependencies form a cycle. Fix the order before starting."

# Tried to save or start a split plan referencing an unknown dependency.
# words: draft
GROUP_BAD_DEP: Sentence = "A part depends on another part that wasn’t found."

# Tried to save or start a split plan with duplicate part IDs.
# words: draft
GROUP_DUPLICATE_PART: Sentence = "Each part needs its own ID."

# Tried to propose a split plan without a session or plan steps.
# words: draft
GROUP_NEED_SOURCE: Sentence = "Choose a session or provide plan steps to split."

# Tried to start a split plan whose target branch does not exist.
# words: draft
GROUP_BAD_TARGET: Sentence = "This target branch wasn’t found."

# Tried to remove a part copy before the whole split plan merged into target.
# words: draft
GROUP_PART_STILL_IN_GROUP: Sentence = "Wait until the whole split plan is merged before removing this copy."

# Tried to merge a single part directly into the target branch before the split plan merges.
# words: draft
GROUP_PART_LAND_BLOCKED: Sentence = "Merge the whole split plan instead of merging this part alone."

# Tried to start a split plan using a local model while no local engine is running.
# words: draft
GROUP_NO_LOCAL_ENGINE: Sentence = "No local model engine is running."

# Tried to save or start a split plan with a secret in a part ID or target branch name.
# words: draft
GROUP_SECRET_IN_FIELD: Sentence = "Remove secret values from part IDs and branch names."


# words: draft
def group_agent_not_ready(name: str) -> Sentence:
    return f"{name} isn’t ready to run a part."


# words: draft
def group_draft_line(parts: int) -> Line:
    return f"Draft, {count(parts, 'part')}"


# words: draft
def group_landed_line(parts: int, target: str) -> Line:
    return f"All {parts} parts in {target}" if parts > 1 else f"Merged into {target}"


# words: draft
def group_ready_line(parts: int) -> Line:
    return f"All {parts} parts ready to merge" if parts > 1 else "Ready to merge"


# words: draft
def group_landing_line(target: str) -> Line:
    return f"Merging into {target}"


# words: draft
def group_part_waiting(target: str) -> Line:
    return f"Waiting for group merge into {target}"


# words: draft
def group_working_count(working: int) -> Part:
    return f"{working} working"


# words: draft
def group_waiting_for(waiting: int, blocker: str | None) -> Part:
    return f"{waiting} waiting for {blocker}" if blocker else f"{waiting} waiting"


# words: draft
def group_merged_count(merged: int) -> Part:
    return f"{merged} ready"


# words: draft
def group_failed_count(failed: int) -> Part:
    return f"{failed} stopped"


# words: draft
def group_clash_with(title: str, files: list[str]) -> Sentence:
    return f"{title} clashes in {files_named(files)}. Nothing was merged."


# ------------------------------------------------------------- documents

# A document or table file could not be read or parsed.
# words: draft
DOC_UNREADABLE: Sentence = "Couldn’t open this file. It wasn’t changed on disk."

# An archive uses a format that Hypergravity does not list, such as .7z or .rar.
# words: draft
ARCHIVE_UNSUPPORTED: Sentence = "Can’t read this archive format. Open it on your Mac."

# An archive could not be parsed because it is damaged or uses an unsupported method.
# words: draft
ARCHIVE_CORRUPT: Sentence = "Couldn’t read this archive. It stayed unchanged on disk."

# The requested item is not in the archive.
# words: draft
ARCHIVE_ENTRY_NOT_FOUND: Sentence = "This item wasn’t found in the archive."

# The requested archive item has an unsafe path, is a link, or is a special file.
# words: draft
ARCHIVE_ENTRY_UNSAFE: Sentence = "This item isn’t safe to preview. Nothing was extracted."

# The requested archive item is encrypted or password-protected.
# words: draft
ARCHIVE_ENTRY_ENCRYPTED: Sentence = "This item is password-protected and can’t be previewed."

# An archive item exceeds the safe preview size or compression ratio limit.
# words: draft
ARCHIVE_ENTRY_TOO_LARGE: Sentence = "Entry is too large to preview safely."

# An archive item is binary or uses an unsupported encoding.
# words: draft
ARCHIVE_ENTRY_BINARY: Sentence = "This item isn’t text and can’t be previewed."

# The requested sheet does not exist in this table.
# words: draft
TABLE_BAD_SHEET: Sentence = "This sheet wasn’t found."

# A CSV or TSV file is larger than 2 MB and cannot be opened as editable text.
# words: draft
CSV_TOO_LARGE_FOR_TEXT: Sentence = "Too large to edit as text."

# An MCP App preview URI is missing, malformed, or does not use the ui:// scheme.
# words: draft
MCP_APP_BAD_URI: Sentence = "This preview address isn’t valid."

# The MCP server named in an MCP App preview request does not exist.
# words: draft
MCP_APP_SERVER_NOT_FOUND: Sentence = "This tool server wasn’t found."

# The MCP server named in an MCP App preview request is turned off.
# words: draft
MCP_APP_SERVER_DISABLED: Sentence = "Turn on this tool server to load its preview."

# The MCP server cannot serve the requested interactive preview right now.
# words: draft
MCP_APP_UNAVAILABLE: Sentence = "Couldn’t load this interactive preview right now."

# The requested ui:// URI does not match an enabled tool on that server.
# words: draft
MCP_APP_NOT_ALLOWED: Sentence = "This preview isn’t offered by an enabled tool on that server."

# The MCP App resource did not use text/html;profile=mcp-app with text content.
# words: draft
MCP_APP_BAD_MIME: Sentence = "This preview resource isn’t an MCP App HTML page."

# The MCP App HTML resource exceeds the 256 KB preview limit.
# words: draft
MCP_APP_TOO_LARGE: Sentence = "This preview is larger than 256 KB and wasn’t loaded."

# A PDF cannot be read because it requires a password.
# words: draft
DOC_ENCRYPTED: Sentence = "This PDF is password-protected."

# An Office or OpenDocument file cannot be read because it requires a password.
# words: draft
DOC_FILE_ENCRYPTED: Sentence = "This file is password-protected."

# A PDF page contains no embedded or recognized text.
# words: draft
DOC_NO_TEXT: Sentence = "No readable text on this page."

# The document helper binary is missing or cannot start.
# words: draft
NO_DOCS_HELPER: Sentence = "Can’t read PDFs. A required component is missing or damaged."

# The document helper binary stopped or returned an invalid reply.
# words: draft
DOC_HELPER_FAILED: Sentence = "Couldn’t read this PDF. It stayed unchanged on disk."

# The document helper binary exceeded its timeout.
# words: draft
DOC_HELPER_TIMEOUT: Sentence = "Reading this PDF timed out."

# A document uses a format that reading, creating, or diffing does not support.
# words: draft
DOC_UNSUPPORTED: Sentence = "This document format isn’t supported."

# A changed document could not be parsed for a structural comparison.
# words: draft
DOC_DIFF_UNCOMPARABLE: Line = "Changed, couldn’t compare contents"


# Active step line when running local OCR on a PDF page.
# words: draft
def running_ocr(page: int, file: str | None) -> Line:
    return f"Running OCR on page {page} of {file}" if file else f"Running OCR on page {page}"


# Structural document diff lines shown in Changes.
# words: draft
def doc_diff_unit_added(label: str) -> Line:
    return f"{label}: added"


# words: draft
def doc_diff_unit_removed(label: str) -> Line:
    return f"{label}: removed"


# words: draft
def doc_diff_unit_changed(label: str) -> Line:
    return f"{label}: changed"


# words: draft
def doc_diff_changed_text(label: str, before: str, after: str) -> Line:
    return f"{label}: changed “{before}” to “{after}”"


# words: draft
def doc_diff_added_text(label: str, text: str) -> Line:
    return f"{label}: added “{text}”"


# words: draft
def doc_diff_removed_text(label: str, text: str) -> Line:
    return f"{label}: removed “{text}”"


# words: draft
def doc_diff_title_changed(label: str) -> Line:
    return f"{label}: title changed"


# words: draft
def doc_diff_notes_changed(label: str) -> Line:
    return f"{label}: speaker notes changed"


# words: draft
def doc_diff_table_changed(label: str) -> Line:
    return f"{label}: table changed"


# words: draft
def doc_diff_cell_changed(where: str, ref: str, before: str | None, after: str | None) -> Line:
    if before is None and after is None:
        return f"{where}: {ref} changed"
    if not before:
        return f"{where}: {ref} added “{after}”"
    if not after:
        return f"{where}: {ref} removed “{before}”"
    return f"{where}: {ref} changed “{before}” to “{after}”"

# Sparse checkout patterns require Git 2.35 or newer.
# words: draft
SPARSE_NEEDS_NEWER_GIT: Part = "Sparse patterns need Git 2.35 or newer"

# Strict running-program check could not reach the engine.
# words: draft
ENGINE_UNAVAILABLE: Sentence = "Can’t check running programs right now. Try again shortly."


# ------------------------------------------------------------- preview

# A booted simulator is already free when another simulator boot is requested.
# words: draft
def simulator_already_booted(name: str) -> Sentence:
    return f"{name} is already booted and free. Use it to save memory."


# No iOS simulator or simctl tool is available on this Mac.
# words: draft
NO_SIMULATOR: Sentence = "No iOS simulator is available on this Mac."

# Accessibility permission is missing when dispatching simulator taps or typing.
# words: draft
SIMULATOR_ACCESSIBILITY_MISSING: Sentence = (
    "Allow Accessibility for Hypergravity in System Settings to tap or type in the simulator."
)

# The booted simulator window could not be found or did not respond to input.
# words: draft
SIMULATOR_NOT_RESPONDING: Sentence = "Simulator isn’t responding."

# Button allowing an exact external origin for this session.
# words: draft
ALLOW_SITE: Button = "Allow site"

# Button allowing a single risky or signed-in preview action without widening allowed origins.
# words: draft
ALLOW_ONCE: Button = "Allow once"


def _shorten_origin(origin: str, budget: int) -> str:
    if len(origin) <= budget:
        return origin
    if budget <= 1:
        return "…" if budget == 1 else ""
    if budget <= 6:
        return "…" + origin[-(budget - 1) :]
    scheme, sep, rest = origin.partition("://")
    if sep:
        head_len = min(len(scheme) + 3, max(0, budget // 3))
        if head_len == len(scheme) + 3:
            tail_len = budget - head_len - 1
            if tail_len >= 4:
                return f"{scheme}://…{rest[-tail_len:]}"
    return "…" + origin[-(budget - 1) :]


def _fit_with_origin(prefix: str, origin: str, limit: int = 60) -> Line:
    full = f"{prefix}{origin}".rstrip(".")
    if len(full) <= limit:
        return full
    budget = limit - len(prefix)
    if budget >= 8:
        return f"{prefix}{_shorten_origin(origin.rstrip('.'), budget)}".rstrip(".")
    return _trim_words(full, limit).rstrip(".")


# Approval line for opening a non-project origin in Preview.
# words: draft
def wants_to_open_site(origin: str) -> Line:
    cleaned = origin.strip()
    if not cleaned:
        return "Waiting to open a site"
    return _fit_with_origin("Waiting to open ", cleaned)


# Approval line for a risky or input action in Preview.
# words: draft
def wants_to_submit(action: str, origin: str | None = None) -> Line:
    act = action.strip() or "continue"
    cleaned = (origin or "").strip()
    if not cleaned:
        text = f"Waiting to {act}"
        return _trim_words(text, 60).rstrip(".") if len(text) > 60 else text.rstrip(".")
    return _fit_with_origin(f"Waiting to {act} on ", cleaned)


# Approval line when looking at or capturing Preview while a sign-in is active.
# words: draft
def signed_in_look(origin: str | None = None) -> Line:
    cleaned = (origin or "").strip()
    if not cleaned:
        return "Waiting to look at signed-in page"
    return _fit_with_origin("Waiting to look at signed-in ", cleaned)


# Error when browser tools are called with no Mac Preview view attached.
# words: draft
OPEN_MAC_VIEW: Sentence = "Open Preview on your Mac to use the browser."

# Error when an attached Mac Preview view does not answer a browser_command in time.
# words: draft
BROWSER_TIMED_OUT: Sentence = "Preview didn’t respond in time."

# Error when a preview address uses a disallowed scheme or non-project port.
# words: draft
PORT_REFUSED: Sentence = "Only apps started by this project can open here."

# Error when a browser/simulator input action is attempted in Ask or Plan mode.
# words: draft
PREVIEW_READ_ONLY: Sentence = "This browser action isn’t allowed in Ask or Plan mode."

# Shown when a paired phone tries to fetch a proof captured while signed in.
# words: draft
PROOF_MAC_ONLY: Sentence = "Captured while signed in. View it on your Mac."

# Error when an external browser_look is attempted in Ask or Plan mode.
# words: draft
EXTERNAL_PREVIEW_READ_ONLY: Sentence = "External sites can’t be opened in Ask or Plan mode."

# Active step lines for Preview browser and simulator tools.
# words: draft
LOOKS_AT_PREVIEW: Line = "Looking at preview"
# words: draft
CHECKS_CONSOLE: Line = "Checking browser console"
# words: draft
CHECKS_NETWORK: Line = "Checking browser network"
# words: draft
CLICKS_IN_PREVIEW: Line = "Clicking in preview"
# words: draft
TYPES_IN_PREVIEW: Line = "Typing in preview"
# words: draft
TAKES_SCREENSHOT: Line = "Taking preview screenshot"
# words: draft
LOOKS_AT_SIMULATOR: Line = "Looking at simulator"
# words: draft
TAPS_SIMULATOR: Line = "Tapping simulator"
# words: draft
TYPES_IN_SIMULATOR: Line = "Typing in simulator"


# ------------------------------------------------------------- rights

# A paired device tried an action beyond its allowed rights.
# words: draft
INSUFFICIENT_RIGHTS: Sentence = "This device doesn’t have permission for that. Change rights on your Mac."

# A guest tried an action outside its shared session.
# words: draft
GUEST_NO_ACCESS: Sentence = "Guest links only allow viewing and suggesting in that session."

# An action is only available directly on the Mac running Hypergravity.
MAC_ONLY: Sentence = "This can only be done on your Mac."


# -------------------------------------------------------- several repositories


def _fit_short(text: str, limit: int = 60) -> str:
    cleaned = " ".join(text.split()).rstrip(".")
    if len(cleaned) <= limit:
        return cleaned
    return _trim_words(cleaned, limit)


def _trim_sentence_words(text: str, limit: int) -> str:
    cleaned = " ".join(text.split()).rstrip(" ,;:.…")
    if len(cleaned) <= limit:
        return cleaned
    cut = cleaned[:limit]
    if limit < len(cleaned) and cleaned[limit].isspace() and len(cut.rstrip()) < limit:
        short = cut.rstrip()
    elif " " in cut:
        short = cut.rsplit(None, 1)[0]
    else:
        short = cut
    return short.rstrip(" ,;:.…")


def _fit_sentence(text: str, limit: int = 160) -> str:
    cleaned = " ".join(text.split()).rstrip(".…")
    if not cleaned:
        return ""
    if len(cleaned) + 1 <= limit:
        return cleaned + "."
    return _trim_sentence_words(cleaned, limit - 1) + "."


def _short_repo_name(name: str, room: int) -> str:
    cleaned = " ".join(name.split())
    if len(cleaned) <= room:
        return cleaned
    if room <= 1:
        return "…"
    return cleaned[: room - 1].rstrip(" ,;:-_") + "…"


def _repo_list(names: list[str], room: int) -> str:
    if not names:
        return "a repository"
    if len(names) == 1:
        return _short_repo_name(names[0], room)
    joined = ", ".join(names)
    if len(joined) <= room:
        return joined
    short = f"{names[0]} and {len(names) - 1} more"
    if len(short) <= room:
        return short
    prefix_room = room - len(f" and {len(names) - 1} more")
    if prefix_room >= 4:
        return f"{_short_repo_name(names[0], prefix_room)} and {len(names) - 1} more"
    return count(len(names), "repository", "repositories")


# Shown when no repository in a multi-repository session has changes.
# words: draft
MULTI_CHANGES_EMPTY: Note = "No changes"

# Shown beside a repository that has no remote configured.
# words: draft
NO_REMOTE_LOCAL_ONLY: Note = "No remote, local only"

# Shown beside a partial multi-repository merge.
# words: draft
MULTI_PARTIAL_NOTE: Sentence = "Review per-repository state before retrying."

# Shown when a merge stopped after a crash before any branch moved.
# words: draft
MULTI_INTERRUPTED_CLEAN: Sentence = "Merge interrupted before any branch changed. Ready to retry."

# Short session-list line for a clean interrupted multi-repository merge.
# words: draft
MULTI_INTERRUPTED_LINE: Line = "Merge interrupted before any branch changed, ready to retry"

# Shown in the confirm sheet before merging several repositories.
# words: draft
MULTI_MERGE_NOTE: Sentence = "Merges all or none, verifying every added line."

# Multi-repository buttons.
# words: draft
COMMIT_ALL: Button = "Commit all"
# words: draft
PUSH_ALL: Button = "Push all"
# words: draft
OPEN_PULL_REQUESTS: Button = "Open pull requests"
# words: draft
UNDO_MERGE: Button = "Undo merge"
# words: draft
REVERT_MERGED: Button = "Revert merged"
# words: draft
RETRY_REMAINING: Button = "Retry remaining"


# Retries a failed push for one repository.
# words: draft
def retry_repo(repo_name: str) -> Button:
    cleaned = repo_name.strip()
    if cleaned and len(cleaned.split()) == 1 and len(cleaned) <= 18:
        return f"Retry {cleaned}"
    return TRY_AGAIN


# Confirm button for merging `repo_count` repositories together.
# words: draft
def multi_merge_button(repo_count: int) -> Button:
    return f"Merge {repo_count}"


# Confirm sheet heading for merging several repositories.
# words: draft
def multi_merge_title(repo_count: int, branch: str | None) -> Question:
    target = f" into {branch}" if branch else ""
    label = count(repo_count, "repository", "repositories")
    text = f"Merge {label}{target}?"
    if len(text) <= 160:
        return text
    return f"Merge {label}?"


# Summary at the top of Changes for a multi-repository session.
# words: draft
def multi_changes_summary(changed_count: int, unchanged_count: int) -> Note:
    if changed_count <= 0:
        return MULTI_CHANGES_EMPTY
    changed_part = f"{count(changed_count, 'repository', 'repositories')} changed"
    if unchanged_count <= 0:
        return _fit_short(changed_part)
    return _fit_short(f"{changed_part}, {unchanged_count} unchanged")


# Line when repositories changed and checks are not known yet.
# words: draft
def multi_changed_repos(repo_count: int) -> Line:
    return _fit_short(f"{count(repo_count, 'repository', 'repositories')} changed")


# Line when changed repositories have no checks chosen.
# words: draft
def multi_without_checks(repo_count: int) -> Line:
    return _fit_short(f"{count(repo_count, 'repository', 'repositories')} changed, no checks chosen")


# Line when chosen checks have not run for the current files.
# words: draft
def multi_not_checked(repo_count: int) -> Line:
    return _fit_short(f"{count(repo_count, 'repository', 'repositories')} changed, checks not run")


# Line when a person stopped checks for a multi-repository session.
# words: draft
def multi_checks_stopped(repo_count: int) -> Line:
    return _fit_short(f"{count(repo_count, 'repository', 'repositories')} changed, checks stopped")


# Line when all chosen checks passed across changed repositories.
# words: draft
def multi_checks_passed(passed_count: int, repo_count: int) -> Line:
    base = checks_passed(passed_count)
    if repo_count <= 1:
        return _fit_short(base)
    return _fit_short(f"{base} across {count(repo_count, 'repository', 'repositories')}")


# Active line while checks run in one repository.
# words: draft
def multi_running_checks(repo_name: str) -> Line:
    prefix = "Running checks in "
    return f"{prefix}{_short_repo_name(repo_name, 60 - len(prefix))}"


# Line when one or more repositories clash before any branch moved.
# words: draft
def multi_clash(clash_names: list[str], waiting_names: list[str]) -> Line:
    if not waiting_names:
        prefix = "Clash in "
        return f"{prefix}{_repo_list(clash_names, 60 - len(prefix))}"
    fallback_who = (
        4 if len(clash_names) <= 1 else len(count(len(clash_names), "repository", "repositories"))
    )
    if len(waiting_names) == 1:
        wait_room = min(18, max(6, 60 - len("Clash in ") - fallback_who - len(",  wasn’t merged")))
        wait_part = f", {_short_repo_name(waiting_names[0], wait_room)} wasn’t merged"
    else:
        joined = ", ".join(waiting_names)
        max_wait = 60 - len("Clash in ") - fallback_who - len(",  weren’t merged")
        if len(joined) <= max_wait:
            wait_part = f", {joined} weren’t merged"
        else:
            wait_part = f", {len(waiting_names)} others weren’t merged"
    room = 60 - len("Clash in ") - len(wait_part)
    who = _repo_list(clash_names, max(room, 4))
    return _fit_short(f"Clash in {who}{wait_part}")


# Note beside Resolve clash in a multi-repository session.
# words: draft
def multi_clash_note(clash_names: list[str], repo_count: int = 2) -> Note:
    if len(clash_names) == 1:
        if repo_count == 2:
            prefix = "Both repositories wait until "
        elif repo_count > 2:
            prefix = f"All {repo_count} repositories wait until " if repo_count < 100 else "All repositories wait until "
        else:
            prefix = "Waiting until "
        suffix = " is resolved"
        who = _short_repo_name(clash_names[0], max(60 - len(prefix) - len(suffix), 4))
        return _fit_short(f"{prefix}{who}{suffix}")
    prefix = "Waiting until "
    suffix = " are resolved"
    who = _repo_list(clash_names, max(60 - len(prefix) - len(suffix), 4))
    return _fit_short(f"{prefix}{who}{suffix}")


# Line when checks failed in one or more repositories before merging.
# words: draft
def multi_checks_failed(failed_names: list[str]) -> Line:
    prefix = "Checks failed in "
    suffix = ", nothing merged"
    who = _repo_list(failed_names, 60 - len(prefix) - len(suffix))
    return _fit_short(f"{prefix}{who}{suffix}")


# Line after a mid-merge failure rolled back every earlier repository.
# words: draft
def multi_rolled_back(
    branch: str | None, failed_names: list[str], reverted_names: list[str]
) -> Line:
    prefix = f"Not merged into {_short_repo_name(branch, 16)}, " if branch else "Not merged, "
    if not reverted_names:
        who = _repo_list(failed_names, max(60 - len(prefix) - len(" failed"), 4))
        return _fit_short(f"{prefix}{who} failed")
    room = 60 - len(prefix) - len(" failed,  reverted")
    if len(failed_names) == 1 and len(reverted_names) == 1:
        half = max(room // 2, 4)
        failed_label = _short_repo_name(failed_names[0], half)
        reverted_label = _short_repo_name(reverted_names[0], max(room - len(failed_label), 4))
        return _fit_short(f"{prefix}{failed_label} failed, {reverted_label} reverted")
    failed_count = str(len(failed_names))
    reverted_count = str(len(reverted_names))
    if len(failed_names) == 1:
        reverted_label = reverted_count
        failed_room = room - len(reverted_label)
        failed_label = _short_repo_name(failed_names[0], failed_room) if failed_room >= 4 else failed_count
    elif len(reverted_names) == 1:
        failed_label = failed_count
        reverted_room = room - len(failed_label)
        reverted_label = _short_repo_name(reverted_names[0], reverted_room) if reverted_room >= 4 else reverted_count
    else:
        failed_label, reverted_label = failed_count, reverted_count
    return _fit_short(f"{prefix}{failed_label} failed, {reverted_label} reverted")


# Line when some repositories merged and others did not.
# words: draft
def multi_partial(merged_names: list[str], unmerged_names: list[str]) -> Line:
    if not unmerged_names:
        return _fit_short(f"{_repo_list(merged_names, 53)} merged")
    if not merged_names:
        return _fit_short(f"{_repo_list(unmerged_names, 46)} wasn’t merged")
    room = 60 - len(" merged,  didn’t")
    merged_room = max(room // 2, 6)
    merged_label = _repo_list(merged_names, merged_room)
    unmerged_label = _repo_list(unmerged_names, max(room - len(merged_label), 6))
    return _fit_short(f"{merged_label} merged, {unmerged_label} didn’t")


# Note when rollback skipped a repository whose target branch moved.
# words: draft
def multi_unsafe_note(unsafe_names: list[str], branch: str | None) -> Sentence:
    target = branch or "target"
    who = _repo_list(unsafe_names, 48)
    return _fit_sentence(
        f"Couldn’t revert {who} because {target} moved. Nothing was overwritten."
    )


# Line when a push was refused after another repository went through.
# words: draft
def multi_push_refused(pushed_names: list[str], refused_names: list[str]) -> Line:
    if not pushed_names:
        suffix = " push refused" if len(refused_names) == 1 else " pushes refused"
        return _fit_short(f"{_repo_list(refused_names, 60 - len(suffix))}{suffix}")
    if len(refused_names) == 1:
        suffix = " push refused"
        room = 60 - len("Pushed , ") - len(suffix)
        pushed_label = _repo_list(pushed_names, max(room // 2, 6))
        refused_label = _short_repo_name(refused_names[0], max(room - len(pushed_label), 6))
        return _fit_short(f"Pushed {pushed_label}, {refused_label}{suffix}")
    tail = f", {len(refused_names)} pushes refused"
    pushed_label = _repo_list(pushed_names, max(60 - len("Pushed ") - len(tail), 6))
    return _fit_short(f"Pushed {pushed_label}{tail}")


# Note after a partial push refusal confirming what stayed pushed.
# words: draft
def multi_push_refused_note(pushed_names: list[str]) -> Sentence:
    if len(pushed_names) == 1:
        return _fit_sentence(f"Remote {_short_repo_name(pushed_names[0], 60)} wasn’t changed.")
    return _fit_sentence(f"Remotes for {_repo_list(pushed_names, 60)} weren’t changed.")


# Line after a restart found a push partly finished.
# words: draft
def multi_push_interrupted(pushed_names: list[str], remaining_names: list[str]) -> Line:
    prefix = "Push interrupted, "
    if not pushed_names:
        if not remaining_names:
            return _fit_short("Push interrupted")
        who = _repo_list(remaining_names, max(60 - len(prefix) - len(" not pushed"), 4))
        return _fit_short(f"{prefix}{who} not pushed")
    if not remaining_names:
        who = _repo_list(pushed_names, max(60 - len(prefix) - len(" pushed"), 4))
        return _fit_short(f"{prefix}{who} pushed")
    room = 60 - len(prefix) - len(" pushed,  didn’t")
    if len(pushed_names) == 1 and len(remaining_names) == 1:
        pushed_label = _short_repo_name(pushed_names[0], max(room // 2, 4))
        remaining_label = _short_repo_name(remaining_names[0], max(room - len(pushed_label), 4))
        return _fit_short(f"{prefix}{pushed_label} pushed, {remaining_label} didn’t")
    pushed_count = str(len(pushed_names))
    remaining_count = str(len(remaining_names))
    if len(pushed_names) == 1:
        remaining_label = remaining_count
        pushed_room = room - len(remaining_label)
        pushed_label = _short_repo_name(pushed_names[0], pushed_room) if pushed_room >= 4 else pushed_count
    elif len(remaining_names) == 1:
        pushed_label = pushed_count
        remaining_room = room - len(pushed_label)
        remaining_label = _short_repo_name(remaining_names[0], remaining_room) if remaining_room >= 4 else remaining_count
    else:
        pushed_label, remaining_label = pushed_count, remaining_count
    return _fit_short(f"{prefix}{pushed_label} pushed, {remaining_label} didn’t")


# Line after a restart found a merge partly applied.
# words: draft
def multi_interrupted_partial(merged_names: list[str], unmerged_names: list[str]) -> Line:
    prefix = "Merge interrupted, "
    if not unmerged_names:
        return _fit_short(f"{prefix}{_repo_list(merged_names, max(60 - len(prefix) - len(' merged'), 4))} merged")
    if not merged_names:
        return _fit_short(
            f"{prefix}{_repo_list(unmerged_names, max(60 - len(prefix) - len(' didn’t merge'), 4))} didn’t merge"
        )
    if len(merged_names) == 1 and len(unmerged_names) == 1:
        room = 60 - len(prefix) - len(" merged,  didn’t")
        merged_label = _short_repo_name(merged_names[0], max(room // 2, 4))
        unmerged_label = _short_repo_name(unmerged_names[0], max(room - len(merged_label), 4))
        return _fit_short(f"{prefix}{merged_label} merged, {unmerged_label} didn’t")
    merged_label = (
        _short_repo_name(merged_names[0], 8) if len(merged_names) == 1 else f"{len(merged_names)}"
    )
    unmerged_label = (
        _short_repo_name(unmerged_names[0], 8)
        if len(unmerged_names) == 1
        else f"{len(unmerged_names)}"
    )
    return _fit_short(f"{prefix}{merged_label} merged, {unmerged_label} didn’t")


# Aggregate proof line when all participating repositories arrived in main.
# words: draft
def multi_all_in_main(lines: int, branch: str | None, repo_count: int) -> Line:
    if repo_count <= 1:
        return _fit_short(all_in_main(lines, branch))
    repos = count(repo_count, "repository", "repositories")
    return _fit_short(f"{all_in_main(lines, branch)} across {repos}")


# Aggregate proof line when lines arrived and some changed later.
# words: draft
def multi_in_main_changed(
    lines: int, changed_count: int, branch: str | None, repo_count: int
) -> Line:
    if repo_count <= 1:
        return _fit_short(in_main_and_changed(lines, changed_count, branch))
    repos = count(repo_count, "repository", "repositories")
    if changed_count >= lines:
        where = f" in {branch}" if branch else ""
        return _fit_short(f"All changed later{where}, {repos}")
    where = f" in {branch}" if branch else " merged"
    return _fit_short(f"{lines - changed_count:,} of {lines:,}{where}, {changed_count:,} changed, {repos}")


# Aggregate proof line when the weakest repository could not be fully verified.
# words: draft
def multi_unclear(repo_name: str) -> Line:
    prefix = "Merged, couldn’t verify all lines in "
    return f"{prefix}{_short_repo_name(repo_name, 60 - len(prefix))}"


# Aggregate proof line when lines are missing in one repository.
# words: draft
def multi_lines_lost(lines: int, branch: str | None, repo_name: str) -> Line:
    short_branch = _short_repo_name(branch, 20) if branch else None
    prefix = f"{lines_lost(lines, short_branch)} in "
    return _fit_short(f"{prefix}{_short_repo_name(repo_name, max(60 - len(prefix), 4))}")


# Aggregate line when a repository failed landing for another reason.
# words: draft
def multi_not_landed(branch: str | None, repo_name: str, reason: str) -> Line:
    prefix = f"Not merged into {_short_repo_name(branch, 16)}, " if branch else "Not merged, "
    clean_reason = reason.strip().rstrip(".")
    if not clean_reason:
        return _fit_short(f"{prefix}{_short_repo_name(repo_name, 60 - len(prefix) - len(' failed'))} failed")
    room = 60 - len(prefix) - 2
    who = _short_repo_name(repo_name, max(min(len(repo_name), room // 2), 4))
    left = max(room - len(who), 6)
    return _fit_short(f"{prefix}{who}: {clean_reason[:left]}")


# Error after committing one repository when a later repository stopped.
# words: draft
def multi_commit_partial(committed_names: list[str], failed_name: str, detail: str) -> Sentence:
    committed = _repo_list(committed_names, 40)
    prefix = f"Committed {committed}. Stopped at {failed_name}"
    cleaned = clean_said(detail).rstrip(".…")
    if not cleaned:
        return _fit_sentence(prefix)
    room = 160 - len(prefix) - 3
    if room < 10:
        return _fit_sentence(prefix)
    return _fit_sentence(f"{prefix}: {_trim_sentence_words(cleaned, room)}")


# Error after opening one pull request when a sibling failed.
# words: draft
def multi_pr_partial(opened_label: str, failed_name: str, detail: str) -> Sentence:
    prefix = f"Opened {opened_label}. Stopped at {failed_name}"
    cleaned = clean_said(detail).rstrip(".…")
    if not cleaned:
        return _fit_sentence(prefix)
    room = 160 - len(prefix) - 3
    if room < 10:
        return _fit_sentence(prefix)
    return _fit_sentence(f"{prefix}: {_trim_sentence_words(cleaned, room)}")


# Explains why Undo merge is blocked after a push.
# words: draft
def multi_undo_push_blocked(repo_name: str, remote_name: str) -> Sentence:
    return _fit_sentence(
        f"Can’t undo after pushing {_short_repo_name(repo_name, 40)} to {_short_repo_name(remote_name, 40)}."
    )


# Explains why Undo merge refused because a target branch moved.
# words: draft
def multi_undo_moved_blocked(repo_name: str, branch: str | None) -> Sentence:
    target = branch or "target"
    return _fit_sentence(
        f"Couldn’t undo merge because {target} moved in {_short_repo_name(repo_name, 40)}. Nothing changed."
    )


# Plain non-Git folder summary row with zero Git terms.
# words: draft
def multi_plain_row(repo_name: str, files: int) -> Part:
    return f"{repo_name}, {count(files, 'file')} changed"


# Read-only repository summary row.
# words: draft
def multi_readonly_row(repo_name: str) -> Part:
    return f"{repo_name}, read only, excluded from merges"


# Overflow row for collapsed clean repositories.
# words: draft
def multi_overflow_row(unchanged_count: int) -> Part:
    return f"{unchanged_count:,} unchanged, show all"

# ------------------------------------------------------------- speaking

# words: draft
DECISION_REVIEW: Button = "Review"

# words: draft
DECISION_MUST_READ_AT_STAKE: Sentence = "High-risk action. Open to review before allowing."

# words: draft
DECISION_MUST_READ_DIFF: Sentence = "Open to review file changes before allowing."

# words: draft
DECISION_MUST_READ_SECRET: Sentence = "Enter secret values in the private .env prompt."

# words: draft
DECISION_MUST_READ_LOST: Sentence = "Review lines missing from main before deciding."

# words: draft
DECISION_MUST_READ_QUESTION_MISSING: Sentence = "Open this session to view the updated question."

# words: draft
DECISION_SANDBOX_NOTE: Sentence = "Can only write inside this folder and build caches."

# words: draft
DECISION_UNSANDBOXED_NOTE: Sentence = "Can write anywhere on your Mac."


# ------------------------------------------------------------- glance

# Updating an agent widget slot faster than the 15-second limit.
# words: draft
WIDGET_TOO_FAST: Sentence = "Wait 15 seconds before updating this widget."

# Trying to create a 7th agent widget slot.
# words: draft
WIDGET_TOO_FULL: Sentence = "Limit of 6 agent widgets reached. Remove one first."

# Agent widget payload does not match metric, progress, list, or status.
# words: draft
WIDGET_BAD_FORM: Sentence = "Widget data doesn’t match one of the 4 allowed forms."

# Author name uses a reserved label or invalid value.
# words: draft
WIDGET_BAD_BY: Sentence = "Choose a different author name for this widget."

# ------------------------------------------------------------- moving in

# Tried to continue an imported conversation that is not in the index.
# words: draft
IMPORT_NOT_FOUND: Sentence = "This conversation wasn’t found in the import list."

# Tried to continue an imported conversation whose source file was removed.
# words: draft
IMPORT_FILE_MISSING: Sentence = "The original file was removed. You can start with the cached summary."

# Tried to start a scan or clear the index while another scan is still running.
# words: draft
IMPORT_SCAN_RUNNING: Sentence = "A scan is already running. Wait for it to finish."


# ------------------------------------------------------------- keybindings

# Couldn't read or parse keybindings.json on disk; defaults remain active.
# words: draft
KEYBINDINGS_LOAD_FAILED: Sentence = "Couldn’t load keybindings.json. Previous shortcuts still work."

# Keybindings schema version or structure is invalid.
# words: draft
KEYBINDINGS_BAD_SCHEMA: Sentence = "Couldn’t read these shortcuts. Check the file format and try again."


# A keybinding names a command not in default-keybindings.json.
# words: draft
def key_unknown_command(command: str) -> Sentence:
    return f"Unknown command: {command}."


# A command appears more than once in keybindings.json.
# words: draft
def key_duplicate_command(command: str) -> Sentence:
    return f"Shortcut for {command} is listed more than once."


# A keybinding uses an unsupported or empty key name.
# words: draft
def key_invalid(key: str) -> Sentence:
    return f"Unrecognized key: {key}." if key else "Choose a key for this shortcut."


# A keybinding uses an unsupported modifier name.
# words: draft
def key_invalid_modifier(modifier: str) -> Sentence:
    return f"Unrecognized modifier: {modifier}."


# A keybinding uses an unsupported context name.
# words: draft
def key_invalid_context(context: str) -> Sentence:
    return f"Unrecognized context: {context}."


# A keybinding uses a shortcut reserved by macOS.
# words: draft
def key_reserved(keys: str) -> Sentence:
    return f"{keys} belongs to macOS and can’t be changed."


# A keybinding tries to use Escape, which closes panels and recorders.
# words: draft
def key_escape(keys: str) -> Sentence:
    return f"{keys} is reserved for closing panels and can’t be changed."


# A keybinding uses a fixed menu shortcut from Hypergravity.
# words: draft
def key_fixed_menu(keys: str) -> Sentence:
    return f"{keys} is used by Hypergravity menus and can’t be changed."


# A keybinding uses a text editing shortcut in a view where typing needs it.
# words: draft
def key_editing(keys: str) -> Sentence:
    return f"{keys} is used for editing text in this view."


# A printing key or shift-only key needs Command, Option, or Control.
# words: draft
KEY_MODIFIER_REQUIRED: Sentence = "Add Command, Option, or Control so this doesn’t block typing."


# A bare Return, Delete, or arrow key was assigned in an unsupported context.
# words: draft
def key_context_restricted(keys: str, allowed: str) -> Sentence:
    return f"{keys} can only be used without modifiers {allowed}."


# Two commands share the same shortcut in overlapping contexts.
# words: draft
def key_clash(command: str, context: str) -> Sentence:
    return f"Already used by {command} ({context})."


# ------------------------------------------------------------- phone import

# Only a paired iPhone may import phone-only sessions.
# words: draft
PHONE_IMPORT_ONLY: Sentence = "Only a paired iPhone can copy sessions to your Mac."

# Tried to send a message to an imported iPhone session before switching agents.
# words: draft
PHONE_SESSION_READ_ONLY: Sentence = "Copied from your iPhone. Choose an agent to continue here."


# ------------------------------------------------------------- rules

# Creating or rotating a web message secret when Keychain cannot provide the encryption key.
# words: draft
RULE_KEY_UNAVAILABLE: Sentence = "Can’t save web message secret because the Mac Keychain key is unavailable."

# Saving a rule file or instruction file whose contents moved since it was reviewed.
# words: draft
RULE_TARGET_CHANGED: Sentence = "This file changed elsewhere. Review it before saving."


# ------------------------------------------------------------- terminal

# A session already has 12 running PTY terminals.
# words: draft
TOO_MANY_TERMINALS: Sentence = "At most 12 terminals can run in one session. Close one first."

# Shown when a rule run finishes with no findings, changes, or holds.
# words: draft
RULE_QUIET_NONE: Line = "Nothing to do"

# Shown when a rule stops automatically after hitting its consecutive failure limit.
# words: draft
RULE_FAILED_THREE: Sentence = "Failed 3 times, stopped."

# Shown when a rule TOML file on disk no longer matches the approved hash.
# words: draft
RULE_FILE_CHANGED: Sentence = "Rule file changed. Review it before turning back on."

# Shown when rules pause globally due to low disk space or ENOSPC.
# words: draft
RULE_DISK_LOW: Sentence = "Paused until more disk space is free."

# Shown when an external_once step was interrupted and cannot be retried safely.
# words: draft
RULE_UNCERTAIN: Sentence = "Check whether this finished before running it again."

# Shown when a local_copy step cannot restore from a checkpoint after restart.
# words: draft
RULE_RESTART_MID_STEP: Sentence = "Stopped mid-step after restart."

# Shown when a rule uses an external CLI whose token usage arrives per turn.
# words: draft
RULE_EXTERNAL_BUDGET: Sentence = "This agent reports usage after each turn, not mid-turn."

# Shown when a rule tries to edit files or run commands in a folder without Git.
# words: draft
RULE_NON_GIT_ASK_ONLY: Sentence = "Projects without Git only allow read-only ask rules."

# Shown when the global rules kill switch is enabled.
# words: draft
RULE_PAUSED_ALL: Sentence = "All rules are stopped."

# Shown when a rule hits its daily run cap.
# words: draft
RULE_DAILY_BUDGET: Sentence = "Reached today’s run limit for this rule."

# Shown when a rule run exceeds its max_minutes wall-clock budget.
# words: draft
RULE_TIME_BUDGET: Sentence = "Stopped at the time limit for this rule."

# Shown when a rule run exceeds its max_tokens budget.
# words: draft
RULE_TOKEN_BUDGET: Sentence = "Stopped at the token limit for this rule."

# Shown when a second run is requested while the same rule is already running.
# words: draft
RULE_RUNNING: Sentence = "This rule is already running."

# Shown when approving or denying a step whose state or payload hash changed.
# words: draft
RULE_DECISION_CONFLICT: Sentence = "This step or its preview changed. Review it again."

# Shown when macOS Seatbelt cannot sandbox a rule command.
# words: draft
RULE_SANDBOX_UNAVAILABLE: Sentence = "This Mac can’t sandbox rule commands, so the command didn’t run."


# Shown when a rule stops after a configured consecutive failure count.
# words: draft
def rule_failed_stop(failures: int) -> Sentence:
    if failures == 3:
        return RULE_FAILED_THREE
    return f"Failed {count(failures, 'time')}, stopped."


# Shown when a rule edits its own definition or project instructions.
# words: draft
def rule_protected_change(path: str) -> Line:
    name = Path(path).name or path
    return f"Change protected file {name}"


# Shown when a child agent tries to create, change, enable, delete, or start a rule.
# words: draft
RULE_AGENT_REFUSED: Sentence = "Agents can suggest rules, not create, change, or start them."

# Note inside the rule deletion confirm dialog.
# words: draft
RULE_DELETE_NOTE: Sentence = "Keeps the rule file unless you choose to remove it."

# Shown when a requested rule ID does not exist.
# words: draft
RULE_NOT_FOUND: Sentence = "That rule wasn’t found."

# Shown when a requested suggestion ID does not exist.
# words: draft
RULE_SUGGESTION_NOT_FOUND: Sentence = "That suggestion wasn’t found."

# Shown when acting on a suggestion that is no longer pending.
# words: draft
RULE_SUGGESTION_NOT_PENDING: Sentence = "That suggestion was already handled."

# Shown when a mutating rule request omits explicit confirmation.
# words: draft
RULE_CONFIRM_REQUIRED: Sentence = "Confirm this action before continuing."

# Shown when a rule or suggestion contains secret-shaped text.
# words: draft
RULE_SECRET_FOUND: Sentence = "Remove secret values before saving."

# Shown when a phone tries to enable or run an unapproved rule.
# words: draft
RULE_APPROVE_ON_MAC: Sentence = "Review and turn on this rule on your Mac."

# Shown when a phone tries to create or rotate a web message secret.
# words: draft
RULE_MAC_ONLY_HOOK: Sentence = "Create or rotate web message secrets on your Mac."

# Shown when a web message rule is saved while no relay hook endpoint is connected.
# words: draft
RULE_RELAY_MISSING: Sentence = "Update the relay to receive web messages."

# Shown when rotating a web message secret on a rule with another trigger kind.
# words: draft
RULE_NOT_WEBHOOK: Sentence = "This rule doesn’t use web messages."

# Shown when creating a rule whose slug already exists.
# words: draft
RULE_ALREADY_EXISTS: Sentence = "A rule with that name already exists."

# Shown when trying to run a rule that is currently turned off.
# words: draft
RULE_TURN_ON_FIRST: Sentence = "Turn this rule on before running it."

# Shown when accepting a rule suggestion without valid rule fields.
# words: draft
RULE_ACCEPT_NEEDS_RULE_SPEC: Sentence = "Include valid rule fields before adding this rule."

# Shown in the Rules entry row when all rules are stopped.
# words: draft
RULE_SUMMARY_ALL_STOPPED: Line = "All stopped"

# Shown in the Rules entry row when no rules are turned on or waiting.
# words: draft
RULE_SUMMARY_NONE_ON: Line = "None on"


# Question inside the rule deletion confirm dialog.
# words: draft
def rule_delete_ask(name: str) -> Question:
    return f"Delete “{name}”?"


# Summary shown in the Rules entry row for active and waiting counts.
# words: draft
def rule_summary(on_count: int, waiting_count: int, *, paused_all: bool = False) -> Line:
    if paused_all:
        return RULE_SUMMARY_ALL_STOPPED
    if on_count <= 0 and waiting_count <= 0:
        return RULE_SUMMARY_NONE_ON
    if waiting_count > 0:
        return f"{on_count} on, {waiting_count} waiting"
    return f"{on_count} on"


# ----------------------------------------------------------------- week page

# words: draft
WEEK_IN_MAIN: Part = "In main"

# words: draft
WEEK_WAITING: Part = "Waiting"

# words: draft
WEEK_CAUGHT: Part = "Caught by checks"

# words: draft
WEEK_REWORK: Part = "Rework by agent"

# words: draft
WEEK_SPENT: Part = "Spent"

# words: draft
WEEK_LOCAL_AGENT: Part = "This Mac"


# words: draft
def week_empty(days: int) -> Sentence:
    return f"No finished work in the last {count(days, 'day')}."


# words: draft
def week_in_main(sessions: int, lines: int, branch: str | None) -> Line:
    verb = f"reached {branch}" if branch else "merged"
    base = f"{count(sessions, 'session')} {verb}"
    if lines > 0:
        return f"{base}, {count(lines, 'line')} verified"
    return base


# words: draft
def week_waited_for_you(
    duration: str,
    command: str | None = None,
    project: str | None = None,
    *,
    ask_allow: bool = False,
) -> str:
    if command:
        opening = f"Sessions waited {duration} for you, mostly for `{command}`."
        if ask_allow and project:
            return f"{opening} Always allow it in {project}?"
        return opening
    return f"Sessions waited {duration} for you."


# words: draft
def week_waited_for_agents(duration: str, median: str | None = None) -> Line:
    if median:
        return f"You waited {duration} for agents, {median} median"
    return f"You waited {duration} for agents"


# words: draft
def week_check_caught(check_name: str, failures: int, sessions: int) -> Line:
    return f"{check_name} caught {count(failures, 'failure')} in {count(sessions, 'session')}"


# words: draft
def week_guard_caught(total: int, label: str, *, stopped: bool) -> Line:
    action = "stopped" if stopped else "flagged"
    return f"{total:,} {label} {action}"


# words: draft
def week_rework_agent(name: str, in_main: int, needed_fixes: int, undone: int) -> Line:
    parts = [f"{in_main:,} in main"]
    if needed_fixes:
        fix_word = "fix" if needed_fixes == 1 else "fixes"
        parts.append(f"{needed_fixes:,} needed {fix_word}")
    if undone:
        parts.append(f"{undone:,} undone")
    return f"{name}: {', '.join(parts)}"


# words: draft
def week_spend_agent(
    name: str,
    read_label: str | None,
    cached_percent: int | None,
    cost_label: str | None,
) -> Line:
    parts: list[str] = []
    if read_label:
        parts.append(f"{read_label} read")
    if cached_percent is not None:
        parts.append(f"{cached_percent}% cached")
    if cost_label:
        parts.append(cost_label)
    if not parts:
        return f"{name}: no usage recorded"
    return f"{name}: {', '.join(parts)}"


# words: draft
def week_item_lines(lines: int) -> Note:
    return f"{count(lines, 'line')} verified"


# words: draft
def week_item_in_main(branch: str | None) -> Note:
    return f"Reached {branch}" if branch else "Merged"


# words: draft
def week_item_waited(duration: str) -> Note:
    return f"Waited {duration}"


# words: draft
def week_item_check_failed(check_name: str, failures: int) -> Note:
    return f"{check_name}: {count(failures, 'failure')}"


# words: draft
def week_item_guard(total: int, label: str, *, stopped: bool) -> Note:
    return week_guard_caught(total, label, stopped=stopped)


# words: draft
def week_item_rework(in_main: bool, needed_fixes: bool, undone: bool) -> Note:
    parts: list[str] = []
    if in_main:
        parts.append("in main")
    if needed_fixes:
        parts.append("follow-up fix")
    if undone:
        parts.append("undone")
    return ", ".join(parts) or "not in main"


# words: draft
def week_item_spend(read_label: str | None, cost_label: str | None) -> Note:
    parts = [part for part in (f"{read_label} read" if read_label else None, cost_label) if part]
    return ", ".join(parts) if parts else "no usage recorded"


# ------------------------------------------------------------- places

# Label for the computer running this helper.
# words: draft
THIS_MAC: Part = "This Mac"

# A requested place ID does not exist.
# words: draft
PLACE_NOT_FOUND: Sentence = "That computer wasn’t found."

# Tried to remove this Mac from Places.
# words: draft
CANNOT_FORGET_THIS_MAC: Sentence = "This Mac can’t be removed from Places."

# An action that requires an SSH computer was called on another kind.
# words: draft
NOT_SSH_PLACE: Sentence = "That action is only for SSH computers."

# Tried to install an SSH helper without confirmation.
# words: draft
INSTALL_CONFIRM_REQUIRED: Sentence = "Confirm installation before adding the helper."

# Tried to install an SSH helper when no verified bundle is available.
# words: draft
INSTALL_BUNDLE_MISSING: Sentence = "No helper bundle is available for that computer yet."

# Tried to remove an SSH helper without confirmation.
# words: draft
REMOVE_CONFIRM_REQUIRED: Sentence = "Confirm removal before deleting the helper."

# Tried to forward a port outside 1024..65535.
# words: draft
INVALID_TUNNEL_PORT: Sentence = "Pick a port between 1024 and 65535."

# Tried to forward the helper's own port.
# words: draft
TUNNEL_HELPER_PORT_BLOCKED: Sentence = "Can’t forward Hypergravity’s own port."

# Too many preview tunnels are already open for one place.
# words: draft
TUNNEL_LIMIT_REACHED: Sentence = "Too many open previews for this computer. Close one and try again."

# Tried to close a preview tunnel that is not open.
# words: draft
TUNNEL_NOT_FOUND: Sentence = "That preview tunnel isn’t open."


# Preview tunnel could not reach the requested remote port.
# words: draft
def tunnel_unreachable(port: int, place_name: str | None = None) -> Sentence:
    if place_name:
        return f"Couldn’t reach port {port} on {place_name}. The tunnel was closed."
    return f"Couldn’t reach port {port}. The tunnel was closed."


# ------------------------------------------------------------- guests

# Keychain key is unavailable when creating a guest link.
# words: draft
GUEST_KEYCHAIN_UNAVAILABLE: Sentence = "Couldn’t access your Mac’s Keychain to create a guest link."

# Relay is turned off when creating a guest link.
# words: draft
GUEST_RELAY_OFF: Sentence = "Turn on the relay in Settings to create a guest link."

# Relay does not support or refused guest proof registration.
# words: draft
GUEST_RELAY_UNAVAILABLE: Sentence = "Couldn’t register this guest link on the relay. Try again later."

# Guest link was not found.
# words: draft
GUEST_LINK_NOT_FOUND: Sentence = "This guest link wasn’t found."

# Guest suggestion was not found.
# words: draft
GUEST_SUGGESTION_NOT_FOUND: Sentence = "This suggestion wasn’t found."

# Guest suggestion was already accepted or dismissed.
# words: draft
GUEST_SUGGESTION_RESOLVED: Sentence = "This suggestion was already reviewed."

# Guest suggestion cannot be accepted while the session is already running.
# words: draft
GUEST_SESSION_BUSY: Sentence = "The agent is still working. Stop it or wait before accepting."

# Guest submitted an empty suggestion.
# words: draft
GUEST_SUGGESTION_EMPTY: Sentence = "Enter a suggestion before sending."

# Guest exceeded the suggestion rate limit.
# words: draft
GUEST_RATE_LIMITED: Sentence = "Too many suggestions. Wait a minute and try again."

# Pairing keys rotated while a guest link was being created.
# words: draft
GUEST_PAIRING_ROTATED: Sentence = "Pairing keys changed while creating this guest link. Try again."


# ------------------------------------------------------------- speaking

# A message with images, audio, pins, or attachments exceeds the 12 MB frame cap.
# words: draft
MESSAGE_TOO_LARGE: Sentence = (
    "This message is over the 12 MB limit. Remove an image or shorten the clip."
)

# A message could not be serialized because of invalid characters or values.
# words: draft
MESSAGE_INVALID: Sentence = (
    "This message couldn’t be sent because it contains invalid data."
)

# An audio clip exceeds the 4 MB raw byte limit.
# words: draft
AUDIO_CLIP_TOO_LARGE: Sentence = (
    "This audio clip is over the 4 MB limit. Shorten it and try again."
)

# An audio clip exceeds the 5 minute duration limit.
# words: draft
AUDIO_CLIP_TOO_LONG: Sentence = (
    "This audio clip is longer than 5 minutes. Shorten the clip and try again."
)

# The active model or agent driver does not accept audio input.
# words: draft
AUDIO_UNSUPPORTED: Sentence = (
    "This model doesn’t support audio. Choose another model or dictate instead."
)

# The uploaded audio clip could not be parsed or is empty.
# words: draft
AUDIO_INVALID: Sentence = (
    "This audio clip couldn’t be read. Record it again or dictate instead."
)

# The uploaded audio clip uses a format other than audio/mp4.
# words: draft
AUDIO_BAD_FORMAT: Sentence = (
    "Only audio/mp4 clips are supported. Record a clip again or dictate instead."
)
# Session move requested to the same computer that already holds it.
# words: draft
MOVE_SAME_PLACE: Sentence = "This session is already on this computer."

# Session move requested while a run, check, landing, or restore is active.
# words: draft
MOVE_WHILE_WORKING: Sentence = "Stop the session before moving it to another computer."

# Folder has no Git remote and no target path was specified.
# words: draft
MOVE_NO_REMOTE_TARGET: Sentence = "Pick a matching project folder on that computer before moving."

# Target folder's canonical Git remote does not match the source project.
# words: draft
MOVE_REMOTE_MISMATCH: Sentence = "That folder doesn’t have the same Git remote."

# Target computer is offline or missing its helper.
# words: draft
MOVE_TARGET_NOT_READY: Sentence = "That computer isn’t ready to receive sessions yet."

# Target computer lacks enough free disk space for the move.
# words: draft
MOVE_TARGET_LOW_DISK: Sentence = "That computer doesn’t have enough free disk space for this move."

# Exported session archive exceeds the inline transport cap.
# words: draft
MOVE_BUNDLE_TOO_LARGE: Sentence = "This session is too large to move right now."

# Fork-on-reclaim requested on a session that is not interrupted or moved.
# words: draft
MOVE_NOT_INTERRUPTED: Sentence = "This session isn’t waiting for recovery."

# Move or receive targeted a session already fenced as moved.
# words: draft
MOVE_ALREADY_MOVED: Sentence = "This session was already moved to another computer."

# Move epoch, ID, or state does not match the stored fencing row.
# words: draft
MOVE_CONFLICT: Sentence = "This move no longer matches the session’s current state."

# Incoming move archive failed SHA-256 verification.
# words: draft
MOVE_CHECKSUM_MISMATCH: Sentence = "Move checksum didn’t match. Nothing was changed."

# Transport dropped mid-move.
# words: draft
MOVE_DROPPED: Sentence = "Connection dropped during move."


# Write blocked while a session is transferring, verifying, or awaiting finalize.
# words: draft
def move_in_progress(place_name: str | None = None) -> Sentence:
    if place_name:
        return f"Moving to {place_name}. Wait until it finishes."
    return "This session is moving right now. Wait until it finishes."


# Write blocked because another place owns this session.
# words: draft
def move_held_elsewhere(place_name: str | None = None) -> Sentence:
    if place_name:
        return f"This session is on {place_name}. Open it there or fork it here."
    return "This session is held on another computer. Fork it here to keep working."


# Move refused because Git history tracks one or more secret files.
# words: draft
def move_blocked_by_secrets(paths: list[str]) -> Sentence:
    shown = ", ".join(paths[:5])
    more = f" and {len(paths) - 5} more" if len(paths) > 5 else ""
    return f"Tracked secret files block moving: {shown}{more}."

# words: draft
MOVE_HISTORY_SECRET: Sentence = "A possible secret in the project history blocked the move."


def multi_progress(step: str, name: str) -> str:
    action = {
        "commit": "Committing", "compare": "Comparing", "take_in": "Taking in changes",  # words: draft
        "check": "Checking", "prepare_merges": "Preparing", "apply_local": "Merging",  # words: draft
        "prove": "Verifying lines",  # words: draft
    }[step]
    return f"{action} {name}".strip()[:60]

RELATED_REQUESTS = "Related pull requests"  # words: draft
MULTI_PRIVATE = "Remove private values first."  # words: draft
MULTI_REQUEST_FAILED = "Pushed, couldn’t open the pull request."  # words: draft
MULTI_PUSH_FAILED = "Couldn’t push. Check the remote branch."  # words: draft
MULTI_LINK_FAILED = "Opened, couldn’t add links to the other requests."  # words: draft


def disk_full(free: int | None) -> str:
    if free is None:
        return "Free some space on your Mac to keep working."  # words: draft
    return f"Your Mac has {free // 1_000_000:,} MB free and needs more space to keep working."  # words: draft


DISK_PAUSED = "Stopped because your Mac ran out of space"  # words: draft
