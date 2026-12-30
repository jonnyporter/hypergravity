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

from . import i18n as _i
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
    return first if len(paths) == 1 else _i.t("files_named", "{first} and {value} more", first=first, value=len(paths) - 1)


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
        return _i.t("program_failed", "{opening} It said: {_trim_words}", opening=opening, _trim_words=_trim_words(cleaned, _MAX_SAID))  # words: draft
    if cleaned[-1] in ".!?…":
        return _i.t("program_failed.2", "{opening} It said: {cleaned}", opening=opening, cleaned=cleaned)  # words: draft
    if len(cleaned) == _MAX_SAID:
        return _i.t("program_failed", "{opening} It said: {_trim_words}", opening=opening, _trim_words=_trim_words(cleaned, _MAX_SAID - 1))  # words: draft
    return _i.t("program_failed.3", "{opening} It said: {cleaned}.", opening=opening, cleaned=cleaned)  # words: draft


# ------------------------------------------------------------------ it is over

# A new session. Nobody has written to it yet. No button.
NOTHING_ASKED: Line = _i.Word("NOTHING_ASKED", "Nothing asked yet")

# It answered and changed no file, and nobody has opened the session since. No button.
ANSWERED_UNREAD: Line = _i.Word("ANSWERED_UNREAD", "Answered, unread")

# The same, once a person has opened it.
ANSWERED: Line = _i.Word("ANSWERED", "Answered")


# It changed files in a folder that has no Git, or the part of Hypergravity that reads Git is not
# there. So nothing is said about commits, branches or main. `folder` is the name of the folder.
def changed_in_folder(files: int, folder: str) -> Line:
    return _i.t("changed_in_folder", "{count} changed in {folder}", count=count(files, 'file'), folder=folder)


# It changed files and has just ended. For a second or two nobody knows more yet.
def changed(files: int) -> Line:
    return _i.t("changed", "{count} changed", count=count(files, 'file'))


# It changed files, and nobody has chosen checks (such as the tests) for this project. The button
# is "Merge into main" or "Commit".
def changed_without_checks(files: int) -> Line:
    return _i.t("changed_without_checks", "{count} changed, no checks chosen", count=count(files, 'file'))


# It changed files, and the project has checks that were chosen. They have not run for the files as
# they are now, for example because something was changed by hand since. The button is "Run checks".
def changed_not_checked(files: int) -> Line:
    return _i.t("changed_not_checked", "{count} changed, checks not run", count=count(files, 'file'))


# The same, because a person stopped the checks.
def changed_checks_stopped(files: int) -> Line:
    return _i.t("changed_checks_stopped", "{count} changed, checks stopped", count=count(files, 'file'))


# All checks passed for exactly these files. `checks` counts the single tests where a tool says how
# many there were, and one for each check where it does not. The button is "Merge into main" or
# "Commit".
def checks_passed(checks: int) -> Line:
    return _i.t("checks_passed", "{count} passed", count=count(checks, 'check'))


# The same with a single check that does not count tests. `check` is its name, usually the command,
# such as npm run build.
def check_passed(check: str) -> Line:
    return _i.t("check_passed", "{check} passed", check=check)


def checked_files_only(result: str) -> Line:
    return _i.t("checked_files_only", "{result}, secret file changes excluded", result=_fit_short(result, 29))  # words: draft


# Added to the two lines above when Git can merge it into main as it is.
def and_no_clash(passed: Line) -> Line:
    return _i.t("and_no_clash", "{passed}, no clash", passed=passed)


# Added to the same two lines when another session (`title`) that is not in main yet has changed the
# same lines. This one can be merged anyway. The other one has to deal with it then.
def but_clashes(passed: Line, title: str) -> Line:
    return _i.t("but_clashes", "{passed}, clashes with {title}", passed=passed, title=title)


# It worked right on main. Everything is committed, but the commits are not on the server (GitHub)
# yet. The button is "Push".
def only_on_this_mac(commits: int) -> Line:
    return _i.t("only_on_this_mac.2", "{count} {value} only on your computer", count=count(commits, 'commit'), value=_i.tn("only_on_this_mac", commits, {"one": "is", "other": "are"}))


# The work is finished: it was merged, and every line it added was found in main. `lines` can be 0
# or 1, for example when it only deleted something.
def all_in_main(lines: int, branch: str | None) -> Line:
    if not branch:
        return _i.t("all_in_main", "All {lines} lines merged", lines=lines) if lines > 1 else _i.t("all_in_main.2", "Merged")  # words: draft
    return _i.t("all_in_main.3", "All {lines} lines in {branch}", lines=lines, branch=branch) if lines > 1 else _i.t("all_in_main.4", "Merged into {branch}", branch=branch)


# The same, but later work has changed `changed` of these lines in main since. Nothing is wrong: they
# all arrived, for example before another piece of work wrote both wishes into one line.
def in_main_and_changed(lines: int, changed: int, branch: str | None) -> Line:
    if not branch:
        if changed == lines:
            return _i.t("in_main_and_changed", "Merged, all changed later")  # words: draft
        return _i.t("in_main_and_changed.2", "{value} of {lines} lines merged, {changed} changed later", value=lines - changed, lines=lines, changed=changed)  # words: draft
    if changed == lines:
        return _i.t("in_main_and_changed.3", "In {branch}, all changed later", branch=branch)
    return _i.t("in_main_and_changed.4", "{value} of {lines} lines in {branch}, {changed} changed later", value=lines - changed, lines=lines, branch=branch, changed=changed)


# Added to one of the two lines above once its copy was taken away, and only when Git ignores a file
# there that the project does not have, such as .env. Then the copy is in the Trash and not deleted.
def and_in_trash(line: Line) -> Line:
    return _i.t("and_in_trash", "{line}, copy in Trash", line=line)


# --- its pull request on GitHub. `number` is its number there. Nothing is open on this Mac any more:
# all commits were pushed. The button is "Open on GitHub", which shows its page on GitHub. ---


# Checks run there right now. Nobody has to do anything.
def request_waits_for_checks(number: int) -> Line:
    return _i.t("request_waits_for_checks", "Waiting for checks on pull request {number}", number=number)


# Somebody has to look at it before it may be merged. Nobody here has to do anything.
def request_waits_for_review(number: int) -> Line:
    return _i.t("request_waits_for_review", "Waiting for review on pull request {number}", number=number)


# Everything is fine there. A person merges it on GitHub.
def request_can_be_merged(number: int) -> Line:
    return _i.t("request_can_be_merged", "Pull request {number} ready to merge", number=number)


# It was opened as a draft. A person has to say on GitHub that it is ready.
def request_is_draft(number: int) -> Line:
    return _i.t("request_is_draft", "Pull request {number} is a draft", number=number)


# Somebody has looked at it and asks for changes. A person reads that, and tells the agent.
def request_needs_changes(number: int) -> Line:
    return _i.t("request_needs_changes", "Changes requested on pull request {number}", number=number)


# On GitHub `branch` has changed the same lines, so it cannot be merged there. This Mac does not have
# those commits yet.
def request_clashes(number: int, branch: str | None) -> Line:
    if not branch:
        return _i.t("request_clashes", "Pull request {number} clashes on GitHub", number=number)  # words: draft
    return _i.t("request_clashes.2", "Pull request {number} clashes with {branch} on GitHub", number=number, branch=branch)


# `failed` of the checks on GitHub failed.
def request_checks_failed(failed: int, number: int) -> Line:
    return _i.t("request_checks_failed", "{count} failed on pull request {number}", count=count(failed, 'check'), number=number)


# It was merged on GitHub. This Mac does not have the new main yet, so nobody has looked for the lines
# there. No button.
def request_was_merged(number: int) -> Line:
    return _i.t("request_was_merged", "Pull request {number} merged", number=number)


# It was merged. The Mac was too busy, so not every line was looked for in main yet. That goes on by
# itself. No button.
def merged_and_looks(branch: str | None) -> Line:
    if not branch:
        return _i.t("merged_and_looks", "Merged, verifying lines")  # words: draft
    return _i.t("merged_and_looks.2", "Merged into {branch}, verifying lines", branch=branch)


# It was merged, but someone has changed the files so much since that not every line can be followed.
# Nothing has to be wrong.
def merged_but_unclear(branch: str | None) -> Line:
    if not branch:
        return _i.t("merged_but_unclear", "Merged, couldn’t verify all lines")  # words: draft
    return _i.t("merged_but_unclear.2", "Merged into {branch}, couldn’t verify all lines", branch=branch)


# ------------------------------------------------------------ it needs a person


# It was merged, but some lines it added are not in main now: a clash was sorted out wrongly, somebody
# took the work back with a revert, or main was replaced by a history without it. The most serious line
# of all. The button shows the lines, or merges them again where that is possible.
def lines_lost(lines: int, branch: str | None) -> Line:
    if not branch:
        return _i.t("lines_lost", "{count} missing after merge", count=count(lines, 'line'))  # words: draft
    return _i.t("lines_lost.2", "{count} missing from {branch}", count=count(lines, 'line'), branch=branch)


# Main has changed the same lines as this work since it began, so the two cannot be merged without a
# decision. `files` are the files with such lines, one at least.
def main_changed_same_lines(branch: str | None, files: list[str]) -> Line:
    if not branch:
        return _i.t("main_changed_same_lines", "Same lines changed in {files_named}", files_named=files_named(files))  # words: draft
    return _i.t("main_changed_same_lines.2", "{_large} changed the same lines in {files_named}", _large=_large(branch), files_named=files_named(files))


# Shown as the other side of a clash when the target branch name is not known.
TARGET_BRANCH: Part = _i.Word("TARGET_BRANCH", "Target branch")  # words: draft


# Checks failed. The numbers count single tests where a tool says how many there were. The buttons
# are "Fix checks" and "Show checks".
def checks_failed(failed: int, checks: int) -> Line:
    return _i.t("checks_failed", "{failed} of {count} failed", failed=failed, count=count(checks, 'check'))


# The same with checks that do not count tests. `check` is the name of the first one that failed,
# usually the command. `others` is how many failed besides that one.
def check_failed(check: str, others: int) -> Line:
    return _i.t("check_failed", "{check} failed, and {others} more", check=check, others=others) if others else _i.t("check_failed.2", "{check} failed", check=check)


# A check ran for so long that it was ended (after 15 minutes).
def check_took_too_long(check: str) -> Line:
    return _i.t("check_took_too_long", "{check} timed out", check=check)


# A check needs a program that is not on this Mac. `program` is its command, such as npm.
def not_installed(program: str) -> Line:
    return _i.t("not_installed", "{program} is not installed", program=program)


# A check runs in a folder below the project that is not there any more.
def check_folder_is_gone(folder: str) -> Line:
    return _i.t("check_folder_is_gone", "Folder {folder} not found", folder=folder)


# A check could not start, and nobody can say why.
def check_did_not_start(check: str) -> Line:
    return _i.t("check_did_not_start", "{check} couldn’t start", check=check)


# Only in the list of checks: a person stopped this one.
def check_was_stopped(check: str) -> Line:
    return _i.t("check_was_stopped", "{check} stopped", check=check)


# Only in the list of checks: it had to run in the folder itself, and files changed there meanwhile.
# So its result says nothing.
def changed_while_checking(check: str) -> Line:
    return _i.t("changed_while_checking", "Files changed during {check}", check=check)


# The person pressed Stop, and files were changed before that. `step` is a text of `step_of_plan`,
# or None without a plan.
def you_stopped_it(files: int, step: str | None) -> Line:
    return _i.t("you_stopped_it.2", "Stopped by you{value}, {count} changed", value=_i.t("you_stopped_it", " at {step}", step=step) if step else '', count=count(files, 'file'))


# The person pressed Stop before it changed anything.
YOU_STOPPED_IT_EARLY: Line = _i.Word("YOU_STOPPED_IT_EARLY", "Stopped by you, no files changed")

# The person pressed Stop, in a session from an older version. Whether files were changed is unknown.
YOU_STOPPED_IT: Line = _i.Word("YOU_STOPPED_IT", "Stopped by you")


# It ended with an error. `reason` is the first sentence of what the agent or the server said.
def failed(reason: str) -> Line:
    return _i.t("failed", "Stopped: {reason}", reason=reason)


# It ended with an error that says nothing.
FAILED: Line = _i.Word("FAILED", "Stopped with an error")


# Another agent, such as Claude Code, stopped at a limit of its own and is not done. `turns` is a number, or empty.
def too_many_turns(turns: str) -> Line:
    return _i.t("too_many_turns", "The agent stopped at its own limit of {turns} steps", turns=turns) if turns else _i.t("too_many_turns.2", "The agent stopped at its own step limit")  # words: draft


# Its last answer was longer than the model can write at once.
CUT_OFF: Line = _i.Word("CUT_OFF", "Answer cut off, too long")

# Hypergravity was closed, or the Mac was turned off, while it was working.
INTERRUPTED: Line = _i.Word("INTERRUPTED", "Cut off when Hypergravity closed on your computer")

# It ended without saying or changing anything.
WITHOUT_ANSWER: Line = _i.Word("WITHOUT_ANSWER", "Stopped without an answer")


# It was to be merged into main, and that did not work for a reason that is neither a clash nor a
# check. Main was not touched. `reason` is one of the texts below, or what Git said. The button is
# "Try again".
def not_landed(branch: str | None, reason: str) -> Line:
    if not branch:
        return _i.t("not_landed", "Not merged, {reason}", reason=reason)  # words: draft
    return _i.t("not_landed.2", "Not merged into {branch}, {reason}", branch=branch, reason=reason)


# Someone has changes in the folder of main that are not committed, in the same files. All of the
# following go into `not_landed`, and have 40 characters at most.
def open_changes_in(files: list[str]) -> Part:
    return _i.t("open_changes_in", "commit {files_named} first", files_named=files_named(files))


# Others merged into main each time it was about to be merged, three times in a row.
def kept_moving(branch: str | None) -> Part:
    if not branch:
        return _i.t("kept_moving", "the target branch kept changing")  # words: draft
    return _i.t("kept_moving.2", "{branch} kept changing", branch=branch)


# Someone is in the middle of a merge or a rebase in the folder of main.
IN_THE_MIDDLE: Part = _i.Word("IN_THE_MIDDLE", "merge already in progress")


# Both sides have a new file with the same name, one with capitals and one without, such as README.md
# and Readme.md. Git keeps both, a Mac has room for one, so one of them would be gone after the merge.
# The agent has to give one of them another name.
def differ_in_capitals(files: list[str]) -> Part:
    return _i.t("differ_in_capitals", "same name on macOS: {files_named}", files_named=files_named(files))


# A new file looks as if it held keys or passwords, so nothing was committed.
def may_hold_secrets(path: str) -> Part:
    return _i.t("may_hold_secrets", "{name} may contain secrets", name=Path(path).name)


# The part of Hypergravity that reads Git gave no answer.
FETCH_FAILED: Part = _i.Word("FETCH_FAILED", "couldn’t fetch the target branch")  # words: draft
UPDATE_FROM_REMOTE: Part = _i.Word("UPDATE_FROM_REMOTE", "bring in the remote changes first")  # words: draft
COULD_NOT_LOOK: Part = _i.Word("COULD_NOT_LOOK", "couldn’t read Git")


# A check was stopped, or could say nothing because files changed while it ran.
def said_nothing(check: str) -> Part:
    return _i.t("said_nothing", "{check} didn’t finish", check=check)


# Clear test-guard findings stopped landing and auto-fix.
# words: draft
TEST_CHANGED = _i.Word("tests.changed", "A test now expects something else.")  # words: draft
TEST_REVERSED = _i.Word("tests.reversed", "A test now expects the opposite answer.")  # words: draft
TEST_REVIEW = _i.Word("tests.review", "Review the changed tests before merging.")  # words: draft


def more_tests(n: int) -> str:
    return _i.t("tests.more", "{n} more changed", n=n)  # words: draft


def tests_bent(checks: int, paths: list[str], kinds: set[str] | None = None) -> Line:
    if kinds == {"check_weakened"}:
        fact = _i.t("tests_bent", "{count} weakened", count=count(checks, 'check'))  # words: draft
    elif kinds == {"test_skipped"}:
        fact = _i.t("tests_bent.2", "{count} skipped", count=count(checks, 'test'))  # words: draft
    elif kinds == {"test_removed"}:
        fact = _i.t("tests_bent.3", "{count} removed", count=count(checks, 'test'))  # words: draft
    elif kinds == {"check_removed"}:
        fact = _i.t("tests_bent.4", "{count} removed", count=count(checks, 'check'))  # words: draft
    else:
        fact = _i.t("tests_bent.5", "{count} changed", count=count(checks, 'check'))
    return _i.t("tests_bent.6", "Stopped: {fact} in {files_named}", fact=fact, files_named=files_named(paths))


# Chosen checks still fail after all automatic fix rounds ran.
# words: draft
def rounds_exhausted(failed: int, checks: int, rounds: int) -> Line:
    # words: draft
    return _i.t("rounds_exhausted", "{failed} of {count} still failing, no progress after {count2}", failed=failed, count=count(checks, 'check'), count2=count(rounds, 'round'))


LANDING_INTERRUPTED: Line = _i.Word("LANDING_INTERRUPTED", "Merge interrupted, check files before retrying")


# ------------------------------------------------------ the limit is used up


# The plan the person pays for allows no more for now, and the time of the new start is known.
# `name` is the agent (Claude Code, Codex, Antigravity), `at` a text of `at_a_time`.
def limit_starts_again(name: str, at: str) -> Line:
    return _i.t("limit_starts_again", "{name} limit resets {at}", name=name, at=at)


# Show the other plan’s usage if both fit on one line.
def limit_and_usage(name: str, at: str, other: str, usage: str) -> Line:
    return _i.t("limit_and_usage", "{name} limit resets {at}, {other}: {usage}", name=name, at=at, other=other, usage=usage)  # words: draft


# The same, and nobody knows when it starts again.
def limit_used_up(name: str) -> Line:
    return _i.t("limit_used_up", "{name} limit reached", name=name)


# The time of the new start has come, and nobody asked for it to go on by itself.
def limit_is_over(name: str) -> Line:
    return _i.t("limit_is_over", "{name} can resume", name=name)


# The person chose to wait. It goes on by itself at that time.
def goes_on_at(at: str) -> Line:
    return _i.t("goes_on_at", "Resuming {at}", at=at)


# --------------------------------------------------------------- stop guards

# Shown when a guard stops a run on a folder that has no undo snapshot.
GUARD_NO_SNAPSHOT: Sentence = _i.Word("GUARD_NO_SNAPSHOT", "No checkpoint for this folder. Check changed files before continuing.")  # words: draft


# Stopped after repeating the same error. `at` comes from `at_a_time`, or is empty.
def guard_same_error(at: str, times: int) -> Line:
    when = _i.t("guard_same_error", " {at}", at=at) if at else ""
    return _i.t("guard_same_error.2", "Stopped{when}, same error {count}", when=when, count=count(times, 'time'))  # words: draft


# Same as above when files can be undone. Shown only when it fits within 60 characters.
def guard_same_error_saved(at: str, times: int) -> Line:
    return _i.t("guard_same_error_saved", "{guard_same_error}, files are saved", guard_same_error=guard_same_error(at, times))  # words: draft


# Stopped after turns with no progress. `at` comes from `at_a_time`, or is empty.
def guard_no_progress(at: str, turns: int) -> Line:
    when = _i.t("guard_no_progress", " {at}", at=at) if at else ""
    return _i.t("guard_no_progress.2", "Stopped{when}, same step {count}", when=when, count=count(turns, 'time'))  # words: draft


# Stopped after no output for `seconds`. `at` comes from `at_a_time`, or is empty.
def guard_stall(at: str, seconds: int) -> Line:
    when = _i.t("guard_stall", " {at}", at=at) if at else ""
    return _i.t("guard_stall.2", "Stopped{when}, no output for {span}", when=when, span=span(seconds))  # words: draft


# Stopped before or after emptying a large file.
def guard_file_emptied(file: str, before: bool) -> Line:
    name = Path(file).name or file or _i.t("guard_file_emptied", "a file")
    return _i.t("guard_file_emptied.4", "Stopped {value} emptying {name}", value=_i.t("guard_file_emptied.2", 'before') if before else _i.t("guard_file_emptied.3", 'after'), name=name)  # words: draft


# A large file was emptied. It is only said, the work goes on.
def file_now_empty(file: str, undo: bool, kept: str) -> Sentence:
    name = Path(file).name or file
    said = _i.t("file_now_empty", "{name} is now empty.", name=name)  # words: draft
    if undo:
        said = _i.t("file_now_empty.2", "{said} Use “Undo changes” to bring it back.", said=said)  # words: draft
    if kept:
        said = _i.t("file_now_empty.3", "{said} The previous text is saved in {kept}.", said=said, kept=kept)  # words: draft
    return said


def file_put_back(file: str) -> Sentence:
    return _i.t("file_put_back", "{name} is back as it was.", name=Path(file).name or file)  # words: draft


def nothing_kept() -> Sentence:
    return _i.t("nothing_kept", "The previous text is no longer saved.")  # words: draft


def changed_since(kept: str) -> Sentence:
    return _i.t("changed_since", "The file has changed since then. The previous text is still in {kept}.", kept=kept)  # words: draft


# Stopped because disk space fell below the guard floor or dropped too fast.
def guard_disk_low(at: str, free_gb: float) -> Line:
    when = _i.t("guard_disk_low", " {at}", at=at) if at else ""
    return _i.t("guard_disk_low.2", "Stopped{when}, only {number_of_gigabytes} GB disk space left", when=when, number_of_gigabytes=number_of_gigabytes(free_gb))  # words: draft


# Stopped because free disk space dropped sharply during the run.
def guard_disk_dropped(at: str, drop_gb: float) -> Line:
    when = _i.t("guard_disk_dropped", " {at}", at=at) if at else ""
    return _i.t("guard_disk_dropped.2", "Stopped{when}, disk space dropped {number_of_gigabytes} GB", when=when, number_of_gigabytes=number_of_gigabytes(drop_gb))  # words: draft


# Refusal message returned to a local model when a write would empty a large file.
def guard_blocked_write_lines(file: str, old_lines: int, new_lines: int) -> Sentence:
    name = Path(file).name or file or _i.t("guard_blocked_write_lines", "a file")
    return (  # words: draft
        _i.t("guard_blocked_write_lines.2", "Didn’t empty {name} ({count} to {new_lines}) because secrets aren’t backed up for “Undo”. The file is unchanged.", name=name, count=count(old_lines, 'line'), new_lines=_i.number(new_lines, ","))
    )


# Same refusal when triggered by byte size (for example a single-line minified file).
def guard_blocked_write_bytes(file: str, old_bytes: int, new_bytes: int) -> Sentence:
    name = Path(file).name or file or _i.t("guard_blocked_write_bytes", "a file")
    return (  # words: draft
        _i.t("guard_blocked_write_bytes.2", "Didn’t empty {name} ({count} to {new_bytes}) because secrets aren’t backed up for “Undo”. The file is unchanged.", name=name, count=count(old_bytes, 'byte'), new_bytes=_i.number(new_bytes, ","))
    )


# It went on by itself at that time, and the limit was still used up. It waits once more.
def still_used_up(at: str) -> Line:
    return _i.t("still_used_up", "Still at limit, resuming {at}", at=at)


# How a time is said. Goes into the lines and buttons about limits. `time` looks like 4:00 PM.
# `day` is None for today, "tomorrow", a weekday (Monday), or a date (Jan 4).
def at_a_time(time: str, day: str | None) -> Part:
    return _i.t("at_a_time", "{day} at {time}", day=day, time=time) if day else _i.t("at_a_time.2", "at {time}", time=time)


# Goes into `at_a_time` for the day after today.
TOMORROW: Part = _i.Word("TOMORROW", "tomorrow")

# Goes into `at_a_time` for the day before today.
YESTERDAY: Part = _i.Word("YESTERDAY", "yesterday")  # words: draft


# ------------------------------------------------ what it does at this moment

# The agent has not said yet what it does.
WORKS: Line = _i.Word("WORKS", "Working")


# Added to any of the lines below while the agent follows a plan. The two together have 60
# characters at most, and `doing` is what gets cut.
def with_step(doing: str, step: str) -> Line:
    return _i.t("with_step", "{doing}, {step}", doing=doing, step=step)


# How far it is in its plan. Goes into `with_step` and `you_stopped_it`.
def step_of_plan(number: int, of: int) -> Part:
    return _i.t("step_of_plan", "step {number} of {of}", number=number, of=of)


# The agent is done, and the checks of the project run. `check` is the name of the one that runs,
# usually the command. `others` is how many have not ended besides it.
def runs_checks(check: str, others: int) -> Line:
    return _i.t("runs_checks", "Running {check} and {others} more", check=check, others=others) if others else _i.t("runs_checks.2", "Running {check}", check=check)


# Its checks wait, because checks of other sessions run and the Mac should stay quick.
WAITS_FOR_CHECKS: Line = _i.Word("WAITS_FOR_CHECKS", "Waiting for other checks")

# The person pressed "Merge into main". The next six lines say how far it is, in this order. Some
# are only there for a moment. First: another session of the project (`title`) is merged before it.
def waits_for(title: str) -> Line:
    return _i.t("waits_for", "Waiting for {title}", title=title)


# It commits what is not committed yet.
def commits_files(files: int) -> Line:
    return _i.t("commits_files", "Committing {count}", count=count(files, 'file'))


# It looks whether main has changed the same lines in the meantime.
def compares_with(branch: str | None) -> Line:
    if not branch:
        return _i.t("compares_with", "Checking for clashes")  # words: draft
    return _i.t("compares_with.2", "Comparing with {branch}", branch=branch)


# Main has new commits. They come into the copy first, so that the checks run with them. After this
# the checks run, with the texts for that.
def takes_in(commits: int, branch: str | None) -> Line:
    if not branch:
        return _i.t("takes_in", "Merging {count}", count=count(commits, 'new commit'))  # words: draft
    return _i.t("takes_in.2", "Merging {count} from {branch}", count=count(commits, 'new commit'), branch=branch)


# Everything passed.
def merges_into(branch: str | None) -> Line:
    if not branch:
        return _i.t("merges_into", "Merging changes")  # words: draft
    return _i.t("merges_into.2", "Merging into {branch}", branch=branch)


# It is merged. Now each line that it added is looked for in main.
def looks_for_every_line(branch: str | None) -> Line:
    if not branch:
        return _i.t("looks_for_every_line", "Verifying lines")  # words: draft
    return _i.t("looks_for_every_line.2", "Verifying lines in {branch}", branch=branch)


# It writes what the person will read, not a file.
WRITES_ANSWER: Line = _i.Word("WRITES_ANSWER", "Writing answer")


# It runs a command in the terminal. The command can be cut. None if it is not known yet.
def runs(command: str | None) -> Line:
    return _i.t("runs", "Running `{command}`", command=command) if command else _i.t("runs.2", "Running a command")


# It writes a whole file. In this and the next ones None means that the name is not known yet.
def writes(file: str | None) -> Line:
    return _i.t("writes.2", "Writing {value}", value=file or _i.t("writes", 'a file'))


# It changes a part of a file.
def changes(file: str | None) -> Line:
    return _i.t("changes.2", "Changing {value}", value=file or _i.t("changes", 'a file'))


# It reads a file.
def reads(file: str | None) -> Line:
    return _i.t("reads.2", "Reading {value}", value=file or _i.t("reads", 'a file'))


# It looks at the names of the files in a folder.
def looks_around(folder: str | None) -> Line:
    return _i.t("looks_around.2", "Looking in {value}", value=folder or _i.t("looks_around", 'the folder'))


# It searches names or contents of files for a text.
def looks_for(what: str | None) -> Line:
    return _i.t("looks_for", "Searching for `{what}`", what=what) if what else _i.t("looks_for.2", "Searching files")


# It asks Git what is different.
LOOKS_AT_CHANGES: Line = _i.Word("LOOKS_AT_CHANGES", "Checking changes")

# It ticks off a step of its plan, or writes a new one.
UPDATES_PLAN: Line = _i.Word("UPDATES_PLAN", "Updating plan")


# It searches the web. `what` is None when it did not say for what.
def searches_web(what: str | None) -> Line:
    return _i.t("searches_web", "Searching the web for {what}", what=what) if what else _i.t("searches_web.2", "Searching the web")


# It opens a web page. `page` is the address without https://.
def reads_page(page: str | None) -> Line:
    return _i.t("reads_page.2", "Reading {value}", value=page or _i.t("reads_page", 'a web page'))


# It has given a part of the work to a helper of its own. `task` is what the helper is to do.
def has_helper(task: str | None) -> Line:
    return _i.t("has_helper.2", "Using another agent for {value}", value=task or _i.t("has_helper", 'a task'))


# It uses a tool that Hypergravity does not know. `tool` is the name the agent gives it.
def uses(tool: str) -> Line:
    return _i.t("uses", "Using {tool}", tool=tool)


# ------------------------------------------------------------- a whole project

# These stand on the page of a project. On top is one line about all the work in it. `pieces` of work
# are not in main yet. `lost` of them were merged, and lines of them are missing there.
def on_their_way(pieces: int, lost: int, branch: str | None) -> Line:
    way = _i.t("on_their_way", "{count} not in {branch} yet", count=count(pieces, 'item'), branch=branch) if branch else _i.t("on_their_way.2", "{count} not merged yet", count=count(pieces, 'item'))  # words: draft
    return _i.t("on_their_way.3", "{way}, {lost} with missing lines", way=way, lost=lost) if lost else way


# The same when nothing is open.
def everything_is_in(branch: str | None) -> Line:
    if not branch:
        return _i.t("everything_is_in", "Everything is merged")  # words: draft
    return _i.t("everything_is_in.2", "Everything is in {branch}", branch=branch)


# Small below one of the two. `pieces` of work arrived in the last seven days, maybe none.
def arrived_this_week(pieces: int, branch: str | None) -> Line:
    if not branch:
        return _i.t("arrived_this_week", "{count} merged this week", count=count(pieces, 'item'))  # words: draft
    return _i.t("arrived_this_week.2", "{count} reached {branch} this week", count=count(pieces, 'item'), branch=branch)


# On top, while the project is looked at for the first time. In a large one this takes a minute.
LOOKS_AT_PROJECT: Line = _i.Word("LOOKS_AT_PROJECT", "Scanning project")

# On top, for a folder that Git does not know.
NO_GIT_HERE: Line = _i.Word("NO_GIT_HERE", "No Git in this folder")


def selected_repositories(total: int) -> Line:
    return f"{count(total, 'repository', 'repositories')} selected"  # words: draft

# On top, for a folder with Git in which nobody has made a commit.
NOTHING_COMMITTED_HERE: Line = _i.Word("NOTHING_COMMITTED_HERE", "No commits yet")

# On top, when the part of Hypergravity that reads Git is missing.
LOOKS_AT_NOTHING: Line = _i.Word("LOOKS_AT_NOTHING", "Can’t read Git in this project")


# Titles of pieces of work that have no name of their own. Usually the title of the session, of the
# commit or of the branch stands there. Changes in the folder of the project itself, on main:
def changes_on(branch: str | None) -> Part:
    return _i.t("changes_on", "Changes on {branch}", branch=branch) if branch else _i.t("changes_on.2", "Changes")  # words: draft


# Changes in another folder of the repository that is on no branch. `one` is the name of the folder.
def changes_in(one: str) -> Part:
    return _i.t("changes_in", "Changes in {one}", one=one)


# Lines are missing that were committed on main itself.
def commits_on(branch: str | None) -> Part:
    return _i.t("commits_on", "Commits on {branch}", branch=branch) if branch else _i.t("commits_on.2", "Commits")  # words: draft


# Someone put changes aside with `git stash` and gave them no name.
def stash_on(branch: str | None) -> Part:
    return _i.t("stash_on", "Stash on {branch}", branch=branch) if branch else _i.t("stash_on.2", "Stash")


# A state of the files that was saved, without a name.
SAVED_STATE: Part = _i.Word("SAVED_STATE", "Saved state")

# Commits that no branch has any more, for example after a branch was deleted.
WITHOUT_BRANCH: Part = _i.Word("WITHOUT_BRANCH", "Commits without a branch")


# Below the title of a piece: how far it is. It was merged, and lines of it are missing. `lines` can
# be 0, when a whole file is missing.
def piece_is_lost(lines: int, files: int) -> Note:
    return _i.t("piece_is_lost", "{count} missing", count=count(lines, 'line')) if lines else _i.t("piece_is_lost", "{count} missing", count=count(files, 'file'))


# It has commits that are not in main, and maybe files that are not committed.
def piece_is_committed(commits: int, files: int) -> Note:
    return _i.t("piece_is_committed", "{count}, {count2}", count=count(commits, 'commit'), count2=count(files, 'uncommitted file')) if files else _i.t("piece_is_committed.2", "{count}, not merged", count=count(commits, 'commit'))


# It has no commits yet, only changed files.
def piece_is_open(files: int) -> Note:
    return str(count(files, 'uncommitted file'))


# It is nowhere but in a stash.
ONLY_IN_STASH: Note = _i.Word("ONLY_IN_STASH", "Only in stash")

# Main differs from it, and nobody can say whether that was meant.
PIECE_IS_UNCLEAR: Note = _i.Word("PIECE_IS_UNCLEAR", "Unverified, needs review")

# All of it is in main. `branch` is the real name of that.
def piece_arrived(branch: str | None) -> Note:
    return _i.t("piece_arrived", "In {branch}", branch=branch) if branch else _i.t("piece_arrived.2", "Merged")  # words: draft


# All of it was in main, and someone changed the lines later.
def piece_changed_later(branch: str | None) -> Note:
    return _i.t("piece_changed_later", "In {branch}, changed later", branch=branch) if branch else _i.t("piece_changed_later.2", "Merged, changed later")  # words: draft


# There was no time to compare it.
NOT_COMPARED: Note = _i.Word("NOT_COMPARED", "Comparison timed out")

# Next to a program that still runs although the one that started it has ended, for example the
# server of an agent.
LEFT_OVER: Note = _i.Word("LEFT_OVER", "Parent process ended")


# Next to a program that uses a lot. `cores` of the processor and `gigabytes` of memory.
def uses_much(cores: float, gigabytes: float) -> Note:
    return _i.t("uses_much.2", "{cores} {value}, {number_of_gigabytes} GB memory", cores=_i.number(cores, "g"), value=_i.tn("uses_much", cores, {"one": "core", "other": "cores"}), number_of_gigabytes=number_of_gigabytes(gigabytes))


# After "Stop" at such a program. `ports` are the ones it used, if any.
def has_ended(program: str, ports: list[int]) -> Sentence:
    if not ports:
        return _i.t("has_ended", "{program} stopped.", program=program)
    return _i.t("has_ended.2", "{program} stopped. Port {value} is free.", program=program, value=ports[0]) if len(ports) == 1 else _i.t("has_ended.3", "{program} stopped. Its ports are free.", program=program)


# It has ended, and another program has taken its port at once. `other` is that one.
def ended_but_port_is_used(program: str, port: int, other: str) -> Sentence:
    return _i.t("ended_but_port_is_used", "{program} stopped, but {other} is now using port {port}.", program=program, other=other, port=port)


# It was asked to end and does not. The button next to it ends it by force.
def does_not_end(program: str) -> Sentence:
    return _i.t("does_not_end", "{program} didn’t stop. You can force stop it.", program=program)


# It had ended before anybody pressed "Stop".
HAD_ENDED: Sentence = _i.Word("HAD_ENDED", "Already stopped.")


# The person pressed "Remove copy", and something runs there, for example a server on `port`.
def still_runs_there(program: str, port: int | None) -> Sentence:
    where = _i.t("still_runs_there", "{program} is still running in the copy", program=program) + (_i.t("still_runs_there.2", " on port {port}", port=port) if port else "")
    return _i.t("still_runs_there.3", "{where}. Stop it first.", where=where)


# --------------------------------------------- it asks before it does something

# The line of a session that waits for a yes. The buttons are "Allow", "Deny" and, for a command,
# "Always here". Where Hypergravity can tell what would be gone, it says that. Otherwise it says
# what the agent wants.


# A command deletes files. `is_more` is true when there were too many to count to the end. `where` is
# the name of a folder, or a text of `in_two_places` or `in_places`. None when only single files are
# deleted, two at least.
def deletes_files(files: int, where: str | None, is_more: bool = False) -> Line:
    many = _i.t("deletes_files", "more than {files} files", files=_i.number(files, ",")) if is_more else count(files, "file")
    return _i.t("deletes_files.2", "Deletes {many} in {where}", many=many, where=where) if where else _i.t("deletes_files.3", "Deletes {many}", many=many)


# A command deletes one file.
def deletes_file(name: str) -> Line:
    return _i.t("deletes_file", "Deletes {name}", name=name)


# A command deletes a folder with nothing in it.
def deletes_empty_folder(name: str) -> Line:
    return _i.t("deletes_empty_folder", "Deletes empty folder {name}", name=name)


# Goes into `deletes_files` when a command deletes in two places.
def in_two_places(one: str, two: str) -> Part:
    return _i.t("in_two_places", "{one} and {two}", one=one, two=two)


# The same for three or more.
def in_places(number: int) -> Part:
    return _i.t("in_places", "{number} places", number=number)


# `git reset --hard`: every change that is not in a commit is gone.
THROWS_AWAY: Line = _i.Word("THROWS_AWAY", "Discards uncommitted changes")

# `git push --force`: what is on the server (GitHub) is replaced.
OVERWRITES_SERVER: Line = _i.Word("OVERWRITES_SERVER", "Overwrites the remote branch")

# `git push`: others can see it from then on.
PUSHES: Line = _i.Word("PUSHES", "Pushes to remote")


# One of the lines above, when the command goes on with one more thing.
def stake_then_runs(stake: str, command: str) -> Line:
    return _i.t("stake_then_runs", "{stake}, then runs `{command}`", stake=stake, command=command)


# The same with two things of the kind, such as deleting and pushing. `second` is one of the lines
# above as well.
def stake_then_stake(stake: str, second: str) -> Line:
    return _i.t("stake_then_stake", "{stake}, then {value}{value2}", stake=stake, value=second[0].lower(), value2=second[1:])


# The same when it goes on with several things.
def stake_and_more(stake: str) -> Line:
    return _i.t("stake_and_more", "{stake}, and does more", stake=stake)


# A command about which nothing can be said in advance.
def wants_to_run(command: str) -> Line:
    return _i.t("wants_to_run", "Waiting to run `{command}`", command=command)


# It wants to make a file that is not there yet. `file` is its name, or where it is if that is not in
# the folder of the session. None if it is not known.
def wants_to_write(file: str | None) -> Line:
    return _i.t("wants_to_write.2", "Waiting to create {value}", value=file or _i.t("wants_to_write", 'a file'))


# It wants to change a file that is there.
def wants_to_change(file: str | None) -> Line:
    return _i.t("wants_to_change.2", "Waiting to change {value}", value=file or _i.t("wants_to_change", 'a file'))


# It wants to open a web page. `page` is the address without https://.
def wants_to_open(page: str | None) -> Line:
    return _i.t("wants_to_open.2", "Waiting to read {value}", value=page or _i.t("wants_to_open", 'a web page'))


# It wants to search the web. `what` is None when it did not say for what.
def wants_to_search_web(what: str | None) -> Line:
    return _i.t("wants_to_search_web", "Waiting to search the web for {what}", what=what) if what else _i.t("wants_to_search_web.2", "Waiting to search the web")


# It wants to use a tool that Hypergravity does not know.
def wants_to_use(tool: str) -> Line:
    return _i.t("wants_to_use", "Waiting to use {tool}", tool=tool)


# --------------------------------------------------------------------- buttons

# It is working, or waits for something. Ends the work. What is changed stays changed.
STOP: Button = _i.Word("STOP", "Stop")

# It asks before it does something. Yes, this one time.
ALLOW: Button = _i.Word("ALLOW", "Allow")

# No. The agent hears that and goes on without it.
REFUSE: Button = _i.Word("REFUSE", "Deny")

# Yes, and never ask again for exactly this command in this project.
ALWAYS_ALLOW: Button = _i.Word("ALWAYS_ALLOW", "Always here")

# The agent has a question. Opens it.
ANSWER: Button = _i.Word("ANSWER", "Answer")
QUESTION_PENDING: Line = _i.Word("QUESTION_PENDING", "Waiting for your answer")  # words: draft


# The limit is used up. Another agent takes the session over and goes on.
def use_agent(name: str) -> Button:
    return _i.t("use_agent", "Use {name}", name=name)


# The limit is used up. Waits, and goes on by itself at that time. `at` is a text of `at_a_time`, so
# this one may have more than three words.
def go_on_at(at: str) -> Button:
    return _i.t("go_on_at", "Resume {at}", at=at)


# It ended with an error. Sends the same message once more.
TRY_AGAIN: Button = _i.Word("TRY_AGAIN", "Try again")

# It was stopped or cut off before it was done. The agent goes on with what is still open.
GO_ON: Button = _i.Word("GO_ON", "Continue")

# Puts the files of the session back to how they were before its last message. Can itself be undone.
UNDO_CHANGES: Button = _i.Word("UNDO_CHANGES", "Undo changes")

# Lines did not arrive in main. Shows which ones, and where they were lost.
SHOW_LOST: Button = _i.Word("SHOW_LOST", "Show missing lines")

# Main changed the same lines. The agent of the session takes both changes in, and says how.
FIX_CLASH: Button = _i.Word("FIX_CLASH", "Resolve clash")

# The same. Shows both sides next to each other and changes nothing.
SHOW_CLASH: Button = _i.Word("SHOW_CLASH", "Show clash")

# Files were changed. Opens them.
SHOW_CHANGES: Button = _i.Word("SHOW_CHANGES", "Show changes")

# Files were changed right on main. Makes a commit of them.
COMMIT: Button = _i.Word("COMMIT", "Commit")


# The work is in a copy of its own. Commits it, takes in what is new in main, and merges it.
def merge_into(branch: str | None) -> Button:
    return _i.t("merge_into", "Merge into {branch}", branch=branch) if branch else _i.t("merge_into.2", "Merge")  # words: draft


# Instead of merging it: puts it on GitHub, for others to look at first.
PULL_REQUEST: Button = _i.Word("PULL_REQUEST", "Open pull request")

# It has a pull request. Opens its page on GitHub.
OPEN_REQUEST: Button = _i.Word("OPEN_REQUEST", "Open on GitHub")

# No checks are chosen for the project. Opens the list of what was found (tests, build and so on).
CHOOSE_CHECKS: Button = _i.Word("CHOOSE_CHECKS", "Choose checks")

# The chosen checks have not run for the files as they are now. Runs them.
RUN_CHECKS: Button = _i.Word("RUN_CHECKS", "Run checks")

# Checks failed. The agent of the session gets a message with what failed, and works on it.
FIX_CHECKS: Button = _i.Word("FIX_CHECKS", "Fix checks")

# The same. Opens the list with what each check wrote.
SHOW_CHECKS: Button = _i.Word("SHOW_CHECKS", "Show checks")

# It worked right on main, and the commits are only on this Mac. Sends them to the server.
PUSH: Button = _i.Word("PUSH", "Push")


# The work was merged into main on this Mac. Sends main to the server.
def push_branch(branch: str | None) -> Button:
    return _i.t("push_branch", "Push {branch}", branch=branch) if branch else __getattr__("PUSH")  # words: draft


# The work is in main. Its own copy of the folder is no longer needed. Shown as plain words, not as
# a filled button.
REMOVE_COPY: Button = _i.Word("REMOVE_COPY", "Remove copy")


# ----------------------------------------------------------------------- notes


# Next to "Use Codex", how much of its plan it has used.
def usage_note(name: str, usage: str) -> Note:
    return _i.t("usage_note", "{name}: {usage}", name=name, usage=usage)  # words: draft


# Next to "Merge into main": main has new commits that this work does not have yet. They are taken in
# first. They touch other lines, so nothing is in the way.
def takes_in_first(commits: int, branch: str | None) -> Note:
    if not branch:
        return _i.t("takes_in_first", "Merges {count} first", count=count(commits, 'new commit'))  # words: draft
    return _i.t("takes_in_first.2", "Merges {count} from {branch} first", count=count(commits, 'new commit'), branch=branch)


# Next to "Merge into main": another session has changed the same lines and is not in main yet. This
# one can be merged now. The other one then has to deal with it. Its name can be long and stands
# elsewhere, so it is not repeated here.
OTHER_TAKES_IT_IN: Note = _i.Word("OTHER_TAKES_IT_IN", "Leaves a clash for the other session")


# --------------------------------------------------------- who can work here

# These stand under the name of an agent (Claude Code, Codex, Antigravity) in the list of all agents,
# where one also signs in. The Mac app and the iPhone app show the same text. `name` is the agent, and
# `typed` is something to type in Terminal on the Mac. The Mac app also has that command alone, with a
# button that copies it.


# Its program is not on this Mac. The button opens the page of the maker, where one gets it.
def not_on_this_mac(name: str) -> Sentence:
    return _i.t("not_on_this_mac", "{name} isn’t installed on your computer.", name=name)


# Its program is there, but nobody is signed in to it. The button "Sign in" stands next to it.
def not_signed_in(name: str, typed: str) -> Sentence:
    return _i.t("not_signed_in", "{name} isn’t signed in. Sign in here, or run `{typed}` in Terminal.", name=name, typed=typed)


# The same for one that a person can only sign in to on the Mac (Antigravity). The iPhone shows this
# too, and has no button there.
def not_signed_in_mac_only(name: str, typed: str) -> Sentence:
    return _i.t("not_signed_in_mac_only", "{name} isn’t signed in. Sign in on your computer, or run `{typed}` in Terminal.", name=name, typed=typed)


# The same. The program is part of an app of the maker (`app`, such as ChatGPT), and whoever signs in
# to the app is signed in here too.
def not_signed_in_app(name: str, app: str) -> Sentence:
    return _i.t("not_signed_in_app", "{name} isn’t signed in. Sign in here or in the {app} app.", name=name, app=app)


# The same for Claude Code. There is no button that signs in, because its maker wants people to do
# that themselves. A few seconds after they have, the agent is ready here without another click.
def sign_in_yourself(name: str, typed: str) -> Sentence:
    return _i.t("sign_in_yourself", "{name} isn’t signed in. Run `{typed}` in Terminal, and it will connect automatically.", name=name, typed=typed)


# The program is there but older than what Hypergravity can work with. The command updates it.
def too_old(name: str, version: str, typed: str) -> Sentence:
    return _i.t("too_old", "{name} {version} is too old for Hypergravity. Run `{typed}` in Terminal to update.", name=name, version=version, typed=typed)


# The same. The program is part of an app of the maker, so a newer app is needed. The button opens
# the page where one gets it.
def too_old_app(app: str) -> Sentence:
    return _i.t("too_old_app", "The {app} app on your computer is too old for Hypergravity. Update to the latest version.", app=app)


# The program is there but does not start. `cause` is what it said last, without a period. It can be
# missing.
def does_not_start(name: str, cause: str | None) -> Sentence:
    return _i.t("does_not_start", "{name} couldn’t start: {cause}.", name=name, cause=cause) if cause else _i.t("does_not_start.2", "{name} couldn’t start.", name=name)


# The program starts, but says nothing in time.
def does_not_answer(name: str) -> Sentence:
    return _i.t("does_not_answer", "{name} didn’t respond.", name=name)


# The program starts, but cannot work. `cause` is what it said, without a period.
def has_a_problem(name: str, cause: str) -> Sentence:
    return _i.t("has_a_problem", "{name} can’t run: {cause}.", name=name, cause=cause)


# The program is newer than the one Hypergravity was made for, and lacks something that Hypergravity
# uses. `part` is the name of that, for the person who reports it. Only a newer Hypergravity helps.
# Can also stand under an agent that still works, because the rest of it does.
def no_longer_has(name: str, version: str, part: str) -> Sentence:
    return _i.t("no_longer_has", "{name} {version} no longer includes `{part}`. Hypergravity needs an update to support it.", name=name, version=version, part=part)


# The program starts, but Hypergravity does not understand its answers. Only a newer Hypergravity
# helps.
def answers_differently(name: str, version: str) -> Sentence:
    return _i.t("answers_differently", "Hypergravity can’t read replies from {name} {version}. Hypergravity needs an update for this version.", name=name, version=version)


# The agent works, but it does not tell its models in a way that Hypergravity understands. One can
# only work with the one it picks itself.
TELLS_NO_MODELS: Sentence = _i.Word("TELLS_NO_MODELS", "Can’t read available models, so the agent picks one.")

# The agent works, but it does not tell how much of the plan is used.
TELLS_NO_LIMITS: Sentence = _i.Word("TELLS_NO_LIMITS", "This agent doesn’t report plan usage.")


# In a conversation: nothing happens with the message, because nobody is signed in to the agent.
def sign_in_first(name: str) -> Sentence:
    return _i.t("sign_in_first", "{name} isn’t signed in. Sign in, then try again.", name=name)


# Someone asked for an agent that is not in the catalog anymore, or never was.
# words: draft
AGENT_NOT_AVAILABLE: Sentence = _i.Word("AGENT_NOT_AVAILABLE", "This agent isn’t available.")


# Signed out, with neither a button nor a known Terminal command for this agent.
# words: draft
def sign_in_with_program(name: str) -> Sentence:
    return _i.t("sign_in_with_program", "{name} isn’t signed in. Sign in using {name} itself, then check again.", name=name)


# --------------------------------------------------------------- signing in

# These stand in the same place while a person signs in to an agent. `maker` is OpenAI or Google.


# The person pressed "Sign in". For a second or two nothing more is known.
def asks_the_maker(maker: str) -> Sentence:
    return _i.t("asks_the_maker", "Requesting {maker} sign-in page.", maker=maker)


# The page of the maker has just opened in the browser of this Mac. It waits until the person has
# signed in there. The button is "Cancel", and there is a way to open the page again.
def page_is_open(maker: str) -> Sentence:
    return _i.t("page_is_open", "Sign in on the {maker} page that opened in your browser.", maker=maker)


# The same, but the browser could not be opened. The link to the page stands next to it.
def open_the_page(maker: str) -> Sentence:
    return _i.t("open_the_page", "Open the {maker} sign-in page and sign in.", maker=maker)


# The person signs in on the iPhone, or on another device. The link to the page and the code stand
# next to it.
def type_the_code(maker: str) -> Sentence:
    return _i.t("type_the_code", "Open the {maker} sign-in page, sign in, and enter this code.", maker=maker)


# Nobody signed in for `minutes`, for example because the page was closed. The button is "Sign in"
# again.
def nobody_signed_in(minutes: int) -> Sentence:
    return _i.t("nobody_signed_in", "Sign-in timed out after {count}. Try signing in again.", count=count(minutes, 'minute'))


# The maker did not let the person in, or the person said no there. The button is "Sign in" again.
def not_let_in(maker: str) -> Sentence:
    return _i.t("not_let_in", "{maker} didn’t complete sign-in. Try again.", maker=maker)


# The same, with what the maker's program said about it. `cause` has no period at the end.
def not_let_in_because(maker: str, cause: str) -> Sentence:
    return _i.t("not_let_in_because", "{maker} didn’t complete sign-in: {cause}.", maker=maker, cause=cause)


# The maker's program wanted to open a page that does not belong to the maker. It was not opened.
def not_a_page_of(maker: str) -> Sentence:
    return _i.t("not_a_page_of", "The sign-in link doesn’t belong to {maker}, so it wasn’t opened.", maker=maker)


# Only on the iPhone. The ChatGPT account does not allow to sign in with a code. A person can turn
# that on, or sign in on the Mac, where no code is needed.
NO_CODES_ALLOWED: Sentence = (
    _i.Word("NO_CODES_ALLOWED", "Your ChatGPT account doesn’t allow device code sign-in yet. "
    "Turn it on in ChatGPT security settings, or sign in on your computer.")
)

# Google wants a plan that contains Antigravity.
NEEDS_A_PLAN: Sentence = _i.Word("NEEDS_A_PLAN", "This Google account doesn’t include a plan with Antigravity.")


# Someone asked for a code, but this agent can only be signed in to with a page on the Mac.
def only_on_the_mac(name: str) -> Sentence:
    return _i.t("only_on_the_mac", "Sign in to {name} on your computer.", name=name)


# Someone pressed "Sign in" on a screen that was not up to date. Nothing was done.
def already_signed_in(name: str) -> Sentence:
    return _i.t("already_signed_in", "{name} is already signed in.", name=name)


# --------------------------------------------------- what is sent to the agent

# The person pressed "Resume", "Try again" or "Use Codex", or the time to go on by itself has come.
GO_ON_MESSAGE: Message = "Continue with the remaining work."


# One check that failed. Goes into `fix_checks_message`. `failed` and `of` count its tests and are 0
# when the tool does not say. `folder` is empty for the main folder. `failure` is what the tool said
# about the first thing that failed, three lines at most, or None.
@_i.english
def failed_check(command: str, folder: str, failed: int, of: int, failure: str | None) -> Message:
    where = f" in {folder}" if folder else ""
    numbers = f"{failed} of {of} failed" if of else "failed"
    return f"- `{command}`{where}: {numbers}" + (f"\n\n```\n{failure}\n```" if failure else "")


# One test-guard finding formatted for `fix_checks_message`.
# words: draft
@_i.english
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
@_i.english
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
    if round_number is not None:
        of = f" of {of_rounds}" if of_rounds is not None else ""
        closing += f"\n\nRound {round_number}{of}. Keep agreed decisions and do not weaken tests."  # words: draft
    sections.append(closing)
    return "\n\n".join(sections)


# A file in which both changes stand, or one that Git cannot join at all. Goes into
# `fix_clash_message`. `how` is one of: "marks" (both sides stand in the file, between marks),
# "deleted_here" (the agent deleted it and main changed it), "deleted_there" (the other way round)
# or "whole" (it is not text, such as a picture, and only one of the two can stay).
@_i.english
def disputed_file(path: str, how: str, branch: str | None) -> Message:
    other = branch or "the other branch"  # words: draft
    match how:
        case "deleted_here":
            return f"- `{path}`: you deleted it, and {other} changed it"
        case "deleted_there":
            return f"- `{path}`: {other} deleted it, and you changed it"
        case "whole":
            return f"- `{path}`: check both sides with `git ls-files -u` and decide which names and contents to keep"  # words: draft
    return f"- `{path}`"


# One session's goal formatted for `fix_clash_message` so the agent sees why both sides exist.
# words: draft
@_i.english
def clash_goal(title: str, goal: str) -> Message:
    who = " ".join(title.split()) or "Another session"
    body = " ".join(goal.split())
    if body and body[-1] not in ".?!":
        body += "."
    return f"Goal of “{who}”: {body}"


# The person pressed "Resolve clash". Main (`branch`) is being merged into the branch of the agent at
# this moment, and it has to decide in some places. `files` has a text of `disputed_file` for each
# file, `commits` the titles of the commits with which main changed them, and can be empty.
@_i.english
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
NOT_OFFERED: Sentence = _i.Word("NOT_OFFERED", "Session state changed, so nothing was done. Review the updated state.")

# Someone tried a step in the terminal that has to be looked at in the app.
NEEDS_THE_APP: Sentence = _i.Word("NEEDS_THE_APP", "Open Hypergravity to review this.")


# The person pressed "Remove copy", and something was changed there at the last moment. `branch` is the
# one it was to be in.
def copy_stays(branch: str | None) -> Sentence:
    if not branch:
        return _i.t("copy_stays", "Copy wasn’t removed. It has unmerged changes.")  # words: draft
    return _i.t("copy_stays.2", "Copy wasn’t removed. It has changes not in {branch}.", branch=branch)

# The same, when there is another Git repository inside of the copy, for example a submodule. It can
# have work of its own that nobody else has.
REPOSITORY_IN_COPY: Sentence = _i.Word("REPOSITORY_IN_COPY", "Copy wasn’t removed. It contains another Git repository.")


# A session was deleted, and its copy with it. Git ignores `file`, and it was only there, so the copy is
# in the Trash and not gone.
def copy_in_trash(file: str) -> Sentence:
    return _i.t("copy_in_trash", "Copy moved to the Trash because {file} exists only there.", file=file)


# Work without a project gets a folder of its own. {folder} is such as "~/Hypergravity/2026-12-27 Letter to my landlord".
NO_OWN_FOLDER: Sentence = _i.Word("NO_OWN_FOLDER", "Couldn’t create a folder for this work. Check free disk space and permissions for your home folder.")  # words: draft


def files_stay(folder: str) -> Sentence:
    return _i.t("files_stay", "Its files are still in {folder}.", folder=folder)  # words: draft


# On the question whether a person wants to go on without being asked. Its folder doesn't exist yet.
SURE_NEW_FOLDER = _i.Word("SURE_NEW_FOLDER", "A new folder inside Hypergravity in your home folder")  # words: draft


# A check was to be run or chosen that is not in the project any more, or never was.
NO_SUCH_CHECK: Sentence = _i.Word("NO_SUCH_CHECK", "This check wasn’t found.")

# Someone wants to run the checks of a project for which none are chosen.
NO_CHECKS_CHOSEN: Sentence = _i.Word("NO_CHECKS_CHOSEN", "No checks are chosen for this project yet.")

# Someone wants to run the checks while they run.
CHECKS_ARE_RUNNING: Sentence = _i.Word("CHECKS_ARE_RUNNING", "Checks are already running.")


# ------------------------------------------------------------- in the terminal

# `hyg` shows the same lines and the same names of buttons as the apps. What follows is only there.

# The part of `hyg help` about finished work. The commands are fixed, the words next to them are not.
# 80 characters in a line at most.
HELP_WITH_FINISHED_WORK: Message = _i.Word("HELP_WITH_FINISHED_WORK", """\
Finished work
  hyg check            run checks, --choose which ones, --list all
  hyg clash            show both sides where lines clash
  hyg fix              ask agent to fix failed checks or resolve a clash
  hyg land             run checks, merge into main, verify every added line
  hyg clean-up         remove the copy once all lines are in main
  hyg project          show work not yet in main and any missing lines
  hyg running          list programs running in your projects, --stop PORT
  Commands exit 1 when something needs you, and accept --json.""")

# In `hyg ls`, above the sessions in this state.
STATES: dict[str, Part] = {
    "needs_you": _i.Word("STATES", "Needs you"),
    "ready": _i.Word("STATES.2", "Ready"),
    "working": _i.Word("STATES.3", "Working"),
    "done": _i.Word("STATES.4", "Done"),
}


# Behind the line of a session, after a period: the name of the next button and the command that does
# the same, for example "Merge into main: hyg land".
def with_command(title: str, command: str) -> Part:
    return _i.t("with_command", "{title}: {command}", title=title, command=command)


# `hyg check` asks which of the checks count, once for each project. Below stands a numbered list.
WHICH_CHECKS: Question = _i.Word("WHICH_CHECKS", "Which checks should run automatically when an agent finishes?")

# Below that list.
HOW_TO_CHOOSE: Sentence = _i.Word("HOW_TO_CHOOSE", "Enter numbers separated by spaces, or your own command, then press Return.")

# The same, when nothing was found.
NAME_A_CHECK: Sentence = _i.Word("NAME_A_CHECK", "No checks found. Enter a command to check this project, then press Return.")

# `hyg check --add "make test"`. The command stands above.
RUN_THIS_BY_ITSELF: Question = _i.Word("RUN_THIS_BY_ITSELF", "Run this check automatically when an agent finishes?")

# Somebody was asked which checks count and chose none.
NOTHING_CHOSEN: Sentence = _i.Word("NOTHING_CHOSEN", "No checks chosen, so none will run.")

# A script or an agent called `hyg check`, and nobody has chosen the checks of this project yet.
CHOOSE_IN_A_TERMINAL: Sentence = _i.Word("CHOOSE_IN_A_TERMINAL", "No checks are chosen for this project. Only a person can choose them, in a terminal: hyg check --choose.")

# `hyg check --list` in a project without tests or anything else that could be run.
NO_CHECKS_FOUND: Sentence = _i.Word("NO_CHECKS_FOUND", 'No checks found. Add one with: hyg check --add "make test".')

# Below the results, when nothing had to run because nothing has changed.
PASSED_BEFORE: Sentence = _i.Word("PASSED_BEFORE", "Checks already passed for these files. To rerun: hyg check --again.")


# `hyg check --only router`, and no check is called that.
def names_no_check(named: str) -> Sentence:
    return _i.t("names_no_check", "No check named {named}. List all checks: hyg check --list.", named=named)


# The same, and several are.
def names_many_checks(named: str) -> Sentence:
    return _i.t("names_many_checks", "More than one check matches {named}. List all checks: hyg check --list.", named=named)


# In the list of checks, behind one that never ran.
NOT_RUN_YET: Note = _i.Word("NOT_RUN_YET", "not run yet")

# In the list of checks, behind an older result.
BEFORE_LAST_CHANGE: Note = _i.Word("BEFORE_LAST_CHANGE", "before last change")

# In the list of checks, behind one that counts for the project.
IS_CHOSEN: Note = _i.Word("IS_CHOSEN", "chosen")

# `hyg clash` when nobody else has changed the same files.
NO_CLASH_HERE: Sentence = _i.Word("NO_CLASH_HERE", "No other changes to these files.")

# In `hyg clash`, behind a file whose two sides cannot be shown as lines.
WHOLE_FILE: Note = _i.Word("WHOLE_FILE", "non-text or deleted on one side")

# Headings in `hyg project`. Work that nobody is busy with: stashes, saved states, copies whose work
# is in main.
LIES_AROUND: Part = _i.Word("LIES_AROUND", "To clean up")

# Work that reached main, the newest first.
def has_arrived(branch: str | None) -> Part:
    return _i.t("has_arrived", "In {branch}", branch=branch) if branch else _i.t("has_arrived.2", "Merged")  # words: draft


# Programs in the folders of the project.
RUNS_NOW: Part = _i.Word("RUNS_NOW", "Running")

# The checks that were chosen.
CHECKS_HERE: Part = _i.Word("CHECKS_HERE", "Checks")


# In `hyg project`, below a piece of work: another one changes the same lines. `files` can be several.
def same_lines_as(title: str, files: str) -> Part:
    return _i.t("same_lines_as", "Clashes with {title}: {files}", title=title, files=files)


# At the end of a list that shows only the first few. `command` shows all, or is empty.
def and_more(number: int, command: str) -> Part:
    return _i.t("and_more", "{number} more: {command}", number=number, command=command) if command else _i.t("and_more.2", "{number} more", number=number)


# In `hyg project`, behind lost lines: the commit with which they went.
def lost_in(commit: str, title: str) -> Part:
    return _i.t("lost_in", "since {commit}, {title}", commit=commit, title=title)


# `hyg running` when nothing does.
NOTHING_RUNS: Sentence = _i.Word("NOTHING_RUNS", "No programs running in your projects.")


# `hyg running --stop 5173`, and nothing has this port or number.
def no_program_with(number: int) -> Sentence:
    return _i.t("no_program_with", "No program in your projects uses port or process ID {number}. List all: hyg running.", number=number)


# While it ends, for a few seconds at most.
def stops_program(name: str) -> Line:
    return _i.t("stops_program", "Stopping {name}", name=name)


# Behind the name of a program.
def on_ports(ports: list[int]) -> Part:
    return _i.t("on_ports", "port {value}", value=ports[0]) if len(ports) == 1 else _i.t("on_ports.2", "ports ") + _i.listed(map(str, ports))


# ------------------------------------------------------------- when Git fails us

# Hypergravity has a part of its own that reads Git. These stand where something was asked of it.

# It was not installed with the app, or is broken.
NO_ENGINE: Sentence = _i.Word("NO_ENGINE", "Hypergravity can’t read Git. A required component is missing or damaged.")

# It has ended three times within a minute.
ENGINE_KEEPS_ENDING: Sentence = _i.Word("ENGINE_KEEPS_ENDING", "Hypergravity’s Git component stopped repeatedly. Retrying in a minute.")

# Somebody asked about a project whose folder is not there.
NO_SUCH_FOLDER: Sentence = _i.Word("NO_SUCH_FOLDER", "This folder wasn’t found. If it’s on another drive, connect the drive and try again.")  # words: draft

# It ended before it could answer.
ENGINE_ENDED: Sentence = _i.Word("ENGINE_ENDED", "Hypergravity’s Git component stopped unexpectedly.")

# It took more than a minute, for example in a very large folder.
TOOK_TOO_LONG: Sentence = _i.Word("TOOK_TOO_LONG", "Reading the folder timed out.")

# It did not say what was wrong.
UNKNOWN_PROBLEM: Sentence = _i.Word("UNKNOWN_PROBLEM", "Failed with no details.")

# What it says itself, by the word that it has for it. Everything else that can go wrong there is a
# mistake of ours and says so in its own words.
ENGINE_SAYS: dict[str, Sentence] = {
    # The folder of a session was moved or deleted.
    "no_folder": _i.Word("ENGINE_SAYS", "The session folder wasn’t found."),
    "no_check": NO_SUCH_CHECK,
    # Someone wants to take a check away that the project brings along, such as a script of npm.
    "not_ours": _i.Word("ENGINE_SAYS.2", "Only custom checks can be removed."),
    # A check was to be written for a folder that is not part of the project.
    "outside": _i.Word("ENGINE_SAYS.3", "This folder is outside the project."),
    # A saved state that somebody deleted.
    "no_state": _i.Word("ENGINE_SAYS.4", "The saved state wasn’t found."),
    # Two branches or folders that Git cannot put next to each other.
    "not_comparable": _i.Word("ENGINE_SAYS.5", "Git couldn’t compare these."),
}


# ------------------------------------------------------------- files by hand

# A person has a file open, or makes, renames or deletes one. Each of these is the answer when that was not
# done, and stands on the page of the file. Nothing was written then, and what they typed is still there.

PATH_TROUBLE: Sentence = _i.Word("PATH_TROUBLE", "The computer couldn’t access the file or folder.")  # words: draft
PATH_GONE: Sentence = _i.Word("PATH_GONE", "The computer couldn’t find the file, folder or program.")  # words: draft
DRIVE_UNAVAILABLE: Sentence = _i.Word("DRIVE_UNAVAILABLE", "The computer lost access to the drive. Check its connection.")  # words: draft
PATH_DENIED: Sentence = _i.Word("PATH_DENIED", "The computer denied access to the file or folder.")  # words: draft

# There is no such file. Somebody has deleted or renamed it, or the name leads nowhere.
# words: draft
NO_SUCH_FILE: Sentence = _i.Word("NO_SUCH_FILE", "This file wasn’t found.")

# It is a folder, or something that only programs use, such as a pipe.
# words: draft
NOT_A_FILE: Sentence = _i.Word("NOT_A_FILE", "This can’t be opened as a file.")

# The path leads to a place outside of the project, for example through a link.
# words: draft
FILE_LEADS_OUT: Sentence = _i.Word("FILE_LEADS_OUT", "This is outside the project, so it wasn’t opened.")

# It lies in `.git`, where Git keeps what it knows about the project.
# words: draft
FILE_IN_GIT: Sentence = _i.Word("FILE_IN_GIT", "This belongs to Git. Hypergravity doesn’t open or change it.")

# The person has no right to read or change it, or it is locked in Finder.
# words: draft
FILE_NOT_ALLOWED: Sentence = _i.Word("FILE_NOT_ALLOWED", "macOS denied access to this file. Nothing was changed.")

# A file that goes along with a message isn't there when the message arrives. The app still has it.
def given_gone(name: str) -> Sentence:
    if not name:
        return _i.t("given_gone", "A file didn’t arrive. Send the message again.")  # words: draft
    return _i.t("given_gone.2", "{name} didn’t arrive. Send the message again.", name=name)  # words: draft


# The only limit there is. {size} and {room} are such as "3.4 GB".
def given_no_room(name: str, size: int, room: int) -> Sentence:
    return _i.t(
        "given_no_room", "{name} is {size}, and your computer has {room} of free disk space. Free up disk space and try again.",  # words: draft
        name=name, size=file_size(size), room=file_size(room),
    )


def file_size(size: int) -> str:
    """As the Finder writes it, with a thousand of each."""
    for step, unit in ((10**9, "GB"), (10**6, "MB"), (10**3, "KB")):
        if size >= step:
            return f"{_i.number(size / step, '.1f', trim=True)} {unit}"
    return f"{size} B"


# words: draft
DISK_IS_FULL: Sentence = _i.Word("DISK_IS_FULL", "Not saved, the disk is full. The file is unchanged.")

# The disk did not do what it was asked to, and nobody knows more.
# words: draft
FILE_TROUBLE: Sentence = _i.Word("FILE_TROUBLE", "Not saved, the disk reported an error. The file is unchanged.")

# For a new file, or a new name for one.
# words: draft
NAME_IS_TAKEN: Sentence = _i.Word("NAME_IS_TAKEN", "A file or folder with this name already exists.")

# The new name has a line break or signs that nobody sees, or a folder was to go into itself.
# words: draft
NAME_DOES_NOT_WORK: Sentence = _i.Word("NAME_DOES_NOT_WORK", "This name can’t be used. Try another one.")

# More than 2 MB. Such a file can be looked at, but not changed.
# words: draft
FILE_TOO_LARGE: Sentence = _i.Word("FILE_TOO_LARGE", "Files over 2 MB can’t be edited here. The file is unchanged.")

# It is not a text any more, or one that would come out different when it is written.
# words: draft
NOT_A_TEXT: Sentence = _i.Word("NOT_A_TEXT", "Not saved, this file can’t be written as text. The file is unchanged.")

# A program writes to the same file so often that nothing of the person fits in between.
# words: draft
SOMEBODY_ELSE_WRITES: Sentence = _i.Word("SOMEBODY_ELSE_WRITES", "Not saved, another program keeps changing this file. Try again in a moment.")

# The iPhone asked for a file with keys or sent one, on a way that others in the same network could listen to.
# words: draft
KEYS_NEED_A_SAFE_WAY: Sentence = _i.Word("KEYS_NEED_A_SAFE_WAY", "Keys are only shown or changed on your computer, or over an encrypted connection.")

# The iPhone asked for a file outside of all projects. Also when somebody looks for files there.
# words: draft
NO_KNOWN_PROJECT: Sentence = _i.Word("NO_KNOWN_PROJECT", "This folder isn’t one of your projects.")

# Hypergravity was started again since, or macOS does not let it take a folder out of the Trash.
# words: draft
CANNOT_UNDO: Sentence = _i.Word("CANNOT_UNDO", "Couldn’t restore it. It may still be in the Trash.")

# Somebody looks for words with a pattern that has a mistake in it.
# words: draft
BAD_PATTERN: Sentence = _i.Word("BAD_PATTERN", "This search pattern isn’t valid.")

# Somebody asks to see, copy or take over a value, and the name is not in the file any more.
# words: draft
NO_SUCH_KEY: Sentence = _i.Word("NO_SUCH_KEY", "This name isn’t in the file anymore. Nothing was changed.")

# Stands on the page with names and values instead of them: the file is no text, or far too large for keys.
# words: draft
NO_NAMES_IN_THERE: Sentence = _i.Word("NO_NAMES_IN_THERE", "This file can’t be read as names and values.")

# A new name for `.env` with a space, a hyphen, an accent or a digit at the start.
# words: draft
NOT_A_NAME_FOR_KEYS: Sentence = _i.Word("NOT_A_NAME_FOR_KEYS", "Names can only have letters, digits, and underscores, and can’t start with a digit.")

# Too odd a mix of quotes and signs for one line. Nothing was written, and the page of the file as text can do it.
# words: draft
KEYS_NEED_THE_TEXT: Sentence = _i.Word("KEYS_NEED_THE_TEXT", "Nothing was saved because programs could misread this value. Edit the file as text instead.")


# An agent asked for a key to put into `.env` and waits for the person to enter or decline it.
# words: draft
def wants_a_key(name: str) -> Line:
    return _i.t("wants_a_key", "Waiting for {name}", name=name)


# Someone answered a request for a key that is no longer open, for example on another device.
# words: draft
NO_SUCH_SECRET: Sentence = _i.Word("NO_SUCH_SECRET", "This request is no longer waiting for an answer.")

# Someone sent a blank value for a requested key instead of entering one or declining.
# words: draft
EMPTY_SECRET: Sentence = _i.Word("EMPTY_SECRET", "Enter a value, or decline the request.")


# ------------------------------------------------------------ agreed state

# Someone saved changes to the agreed state using an older revision.
# words: draft
AGREED_CHANGED: Sentence = _i.Word("AGREED_CHANGED", "Agreed state changed elsewhere. Reload before saving.")

# Someone tried to save a check whose command or folder contains a secret value.
# words: draft
CHECK_HAS_SECRET: Sentence = _i.Word("CHECK_HAS_SECRET", "Check commands and folders can’t include secret values.")

# Someone tried to edit or delete a line comment that was already sent in a message.
# words: draft
COMMENT_ALREADY_SENT: Sentence = _i.Word("COMMENT_ALREADY_SENT", "This comment was already sent and can’t be changed.")

# ------------------------------------------------------------ changes and parts

# Reason appended to `not_landed` when parts of changed files are left out.
# words: draft
def part_excluded_reason(parts: int, paths: list[str]) -> Part:
    return _i.t("part_excluded_reason", "{count} left out in {files_named}", count=count(parts, 'part'), files_named=files_named(paths))


# words: draft
def group_excluded(parts: int, paths: list[str]) -> str:
    return _i.t("group_excluded", "{count} left out in {files_named}. No changes discarded.",
                count=count(parts, "part"), files_named=files_named(paths))


# Full line when landing stops because parts are left out.
# words: draft
def part_excluded(branch: str | None, parts: int, paths: list[str]) -> Line:
    return not_landed(branch, part_excluded_reason(parts, paths))


# Someone tried to mark a file fine or clear it after its content changed.
# words: draft
NOT_FINE_CHANGED: Sentence = _i.Word("NOT_FINE_CHANGED", "File changed since it was marked reviewed.")

# Someone tried to undo a part after the file changed on disk.
# words: draft
PART_CHANGED: Sentence = _i.Word("PART_CHANGED", "This section changed on disk. Reload changes before discarding it.")

# Taking back a part could not save an undo snapshot first.
# words: draft
COULD_NOT_SAVE_UNDO: Sentence = _i.Word("COULD_NOT_SAVE_UNDO", "Couldn’t save a backup for this section. Nothing was changed.")

# Someone tried to leave out a part ID that is no longer in the file.
# words: draft
PART_NOT_FOUND: Sentence = _i.Word("PART_NOT_FOUND", "This section isn’t in the file anymore.")

# Someone tried to leave out a part while a merge into main is already running.
# words: draft
PART_LANDING_IN_PROGRESS: Sentence = _i.Word("PART_LANDING_IN_PROGRESS", "A merge is in progress. Wait for it to finish before discarding a section.")

# Someone targeted a secret file with part or fine actions.
# words: draft
SECRET_FILE_PARTS: Sentence = _i.Word("SECRET_FILE_PARTS", "Sections of a secret file can’t be changed or marked reviewed here.")

# Someone tried to undo a single part of a deleted file.
# words: draft
PART_DELETED_WHOLE: Sentence = _i.Word("PART_DELETED_WHOLE", "This file was deleted. Restore the whole file instead of discarding a section.")

# Someone tried to undo a part while the agent is still running.
# words: draft
AGENT_RUNNING_UNDO: Sentence = _i.Word("AGENT_RUNNING_UNDO", "The agent is still working. Stop it first.")

# Someone passed a path that leaves the workspace or points inside `.git`.
# words: draft
BAD_FILE_PATH: Sentence = _i.Word("BAD_FILE_PATH", "This path isn’t valid in this project.")


# ------------------------------------------------------------ second-agent review

# No ready agent is available to run a second-agent review.
# words: draft
NO_REVIEW_AGENT: Sentence = _i.Word("NO_REVIEW_AGENT", "No agent ready on this computer to review these changes.")

# No local model is available when reviewing locally.
# words: draft
NO_LOCAL_MODEL: Sentence = _i.Word("NO_LOCAL_MODEL", "No model on this computer is ready to review these changes.")

# The session has no non-secret changes for a reviewer to inspect.
# words: draft
NO_CHANGES_TO_REVIEW: Sentence = _i.Word("NO_CHANGES_TO_REVIEW", "No changes to review yet.")

# Only secret files changed, so nothing is sent to a reviewer.
# words: draft
REVIEW_SECRET_ONLY: Sentence = _i.Word("REVIEW_SECRET_ONLY", "Only secret files changed, so nothing was sent for review.")

# Generic failure sentence when a second-agent review cannot finish.
# words: draft
REVIEW_FAILED: Sentence = _i.Word("REVIEW_FAILED", "Couldn’t complete the review.")

# The review exceeded its time limit.
# words: draft
REVIEW_TIMED_OUT: Sentence = _i.Word("REVIEW_TIMED_OUT", "The review timed out. Try again.")

# The reviewer completed without returning any text.
# words: draft
REVIEW_EMPTY_REPLY: Sentence = _i.Word("REVIEW_EMPTY_REPLY", "The reviewer returned no feedback.")

# A newer review request or cancel arrived before this review started.
# words: draft
REVIEW_SUPERSEDED: Sentence = _i.Word("REVIEW_SUPERSEDED", "This review was replaced or stopped before it started.")
ASKED_NOTHING_ASKED: Sentence = _i.Word("ASKED_NOTHING_ASKED", "No request to check against yet.")  # words: draft
ASKED_NO_MODEL: Sentence = _i.Word("ASKED_NO_MODEL", "No agent or model is ready to check this.")  # words: draft
ASKED_FAILED: Sentence = _i.Word("ASKED_FAILED", "Couldn’t check the work.")  # words: draft
ASKED_TIMED_OUT: Sentence = _i.Word("ASKED_TIMED_OUT", "Checking timed out. Try again.")  # words: draft
ASKED_UNREADABLE: Sentence = _i.Word("ASKED_UNREADABLE", "Couldn’t read the check result. Try again.")  # words: draft


# ------------------------------------------------------ custom endpoints

# A custom endpoint address does not use https:// and is not on this Mac.
# words: draft
ENDPOINT_NEEDS_HTTPS: Sentence = _i.Word("ENDPOINT_NEEDS_HTTPS", "Endpoint address must use https:// unless it’s on this computer.")

# A custom endpoint address is missing, malformed, or contains unsafe characters.
# words: draft
ENDPOINT_INVALID_URL: Sentence = _i.Word("ENDPOINT_INVALID_URL", "Enter a valid endpoint address.")

# A custom endpoint address uses a scheme other than https or http.
# words: draft
ENDPOINT_UNSUPPORTED_SCHEME: Sentence = _i.Word("ENDPOINT_UNSUPPORTED_SCHEME", "Endpoint address must use https:// or http://.")

# A custom endpoint address includes a username, password, or @ in the host part.
# words: draft
ENDPOINT_NO_CREDENTIALS: Sentence = _i.Word("ENDPOINT_NO_CREDENTIALS", "Endpoint address can’t include credentials.")

# A custom endpoint address includes a query string or fragment.
# words: draft
ENDPOINT_NO_QUERY_OR_FRAGMENT: Sentence = _i.Word("ENDPOINT_NO_QUERY_OR_FRAGMENT", "Endpoint address can’t include a query or fragment.")

# A custom endpoint address has no domain or IP address.
# words: draft
ENDPOINT_NO_HOST: Sentence = _i.Word("ENDPOINT_NO_HOST", "Endpoint address needs a domain or IP.")

# A custom endpoint address has an invalid port number.
# words: draft
ENDPOINT_INVALID_PORT: Sentence = _i.Word("ENDPOINT_INVALID_PORT", "Invalid port in endpoint address.")

# A custom endpoint address includes dot segments such as `.` or `..`.
# words: draft
ENDPOINT_NO_RELATIVE_PATH: Sentence = _i.Word("ENDPOINT_NO_RELATIVE_PATH", "Endpoint address can’t include relative path segments.")

# A custom endpoint has no API key saved in Keychain.
# words: draft
ENDPOINT_MISSING_KEY: Sentence = _i.Word("ENDPOINT_MISSING_KEY", "No API key is saved for this endpoint.")

# A custom endpoint was loaded before the HTTP endpoint driver is connected.
# words: draft
ENDPOINT_NOT_READY: Sentence = _i.Word("ENDPOINT_NOT_READY", "Custom endpoints aren’t ready to run yet.")

# A custom endpoint record is missing its protocol or address.
# words: draft
ENDPOINT_NOT_CONFIGURED: Sentence = _i.Word("ENDPOINT_NOT_CONFIGURED", "This endpoint isn’t set up completely. Check its settings on your computer.")

# A custom endpoint session has no model configured.
# words: draft
ENDPOINT_NO_MODEL: Sentence = _i.Word("ENDPOINT_NO_MODEL", "Choose a model for this endpoint before starting a session.")


# A custom endpoint has no API key saved in Keychain.
# words: draft
def endpoint_key_missing(name: str) -> Sentence:
    return _i.t("endpoint_key_missing", "No API key is saved for {name}. Add one in Settings, Agents.", name=name)


# A custom endpoint replied with a redirect, which Hypergravity refuses to follow.
# words: draft
def endpoint_redirected(name: str, status: int) -> Sentence:
    return _i.t("endpoint_redirected", "{name} returned a redirect (HTTP {status}). Redirects aren’t followed to keep your API key safe.", name=name, status=status)


# A custom endpoint returned an HTTP error status.
# words: draft
def endpoint_http_failed(name: str, status: int, detail: str) -> Sentence:
    opening = _i.t("endpoint_http_failed", "{name} returned HTTP {status}.", name=name, status=status)
    return program_failed(opening, detail, empty=opening)


# A custom endpoint could not be reached over the network.
# words: draft
def endpoint_unreachable(name: str) -> Sentence:
    return _i.t("endpoint_unreachable", "Couldn’t reach {name}. Check the address and your connection.", name=name)


# A custom endpoint did not answer before the timeout.
# words: draft
def endpoint_timed_out(name: str) -> Sentence:
    return _i.t("endpoint_timed_out", "{name} timed out. Try again.", name=name)


# A custom endpoint closed the stream before finishing.
# words: draft
def endpoint_disconnected(name: str) -> Sentence:
    return _i.t("endpoint_disconnected", "{name} disconnected mid-response. Try again.", name=name)


# A custom endpoint returned JSON that isn’t a completion or event stream.
# words: draft
def endpoint_not_stream(name: str) -> Sentence:
    return _i.t("endpoint_not_stream", "{name} didn’t return an event stream.", name=name)

# Someone tried to add an account for an agent without isolated sign-in folder support.
# words: draft
ACCOUNT_UNSUPPORTED: Sentence = _i.Word("ACCOUNT_UNSUPPORTED", "This agent doesn’t support separate sign-in folders yet.")

# Someone submitted an empty or invalid label when adding an account.
# words: draft
ACCOUNT_LABEL_REQUIRED: Sentence = _i.Word("ACCOUNT_LABEL_REQUIRED", "Enter a label for this account.")

# Someone tried to add an account that already exists for that maker.
# words: draft
ACCOUNT_DUPLICATE_ID: Sentence = _i.Word("ACCOUNT_DUPLICATE_ID", "An account with that label already exists.")

# Someone referenced an account ID that does not exist.
# words: draft
ACCOUNT_NOT_FOUND: Sentence = _i.Word("ACCOUNT_NOT_FOUND", "Account not found.")

# Someone tried to remove an account, custom ACP agent, or endpoint while a session uses it.
# words: draft
STOP_BEFORE_REMOVE_AGENT: Sentence = _i.Word("STOP_BEFORE_REMOVE_AGENT", "Stop the running session before removing this agent.")

# Someone submitted invalid fields when adding a custom ACP agent.
# words: draft
ACP_COMMAND_REQUIRED: Sentence = _i.Word("ACP_COMMAND_REQUIRED", "Enter a name and full command path for this ACP agent.")

# Someone gave a relative command path for a custom ACP agent.
# words: draft
ACP_NO_RELATIVE_COMMAND: Sentence = _i.Word("ACP_NO_RELATIVE_COMMAND", "Use the full path to the ACP program.")

# Someone gave a custom ACP path that is missing or not executable.
# words: draft
ACP_NOT_EXECUTABLE: Sentence = _i.Word("ACP_NOT_EXECUTABLE", "That command isn’t an executable file on your computer.")

# Someone gave an ACP argument that is too long or contains a null byte.
# words: draft
ACP_INVALID_ARGS: Sentence = _i.Word("ACP_INVALID_ARGS", "One of the ACP arguments is too long or contains invalid characters.")

# Someone tried to add a custom ACP agent with a name that is already saved.
# words: draft
ACP_DUPLICATE_ID: Sentence = _i.Word("ACP_DUPLICATE_ID", "A custom ACP agent with that name already exists.")

# Custom ACP probe did not confirm ACP version 1.
# words: draft
ACP_PROBE_FAILED: Sentence = _i.Word("ACP_PROBE_FAILED", "Couldn’t verify ACP version 1. Check the command path and try again.")

# Someone referenced a custom ACP agent ID that does not exist.
# words: draft
ACP_NOT_FOUND: Sentence = _i.Word("ACP_NOT_FOUND", "Custom ACP agent not found.")

# Someone submitted an empty or invalid endpoint name or model.
# words: draft
ENDPOINT_NAME_REQUIRED: Sentence = _i.Word("ENDPOINT_NAME_REQUIRED", "Enter a name and default model for this endpoint.")

# Someone gave an extra model entry that is too long or contains control characters.
# words: draft
ENDPOINT_INVALID_EXTRA_MODELS: Sentence = _i.Word("ENDPOINT_INVALID_EXTRA_MODELS", "One of the extra model names is too long or contains invalid characters.")

# Someone submitted an empty API key when adding a custom endpoint.
# words: draft
ENDPOINT_KEY_REQUIRED: Sentence = _i.Word("ENDPOINT_KEY_REQUIRED", "Enter an API key for this endpoint.")

# Someone submitted an empty API key when editing a custom endpoint.
# words: draft
ENDPOINT_EMPTY_KEY: Sentence = _i.Word("ENDPOINT_EMPTY_KEY", "Enter an API key, or leave the field unchanged to keep the saved key.")

# Someone sent both a new API key and clear_key in the same endpoint update.
# words: draft
ENDPOINT_KEY_CONFLICT: Sentence = _i.Word("ENDPOINT_KEY_CONFLICT", "Either enter a new API key or clear the saved key, not both.")

# Someone submitted an API key containing control characters.
# words: draft
ENDPOINT_KEY_INVALID: Sentence = _i.Word("ENDPOINT_KEY_INVALID", "API key contains invalid characters.")

# Someone tried to add or rename an endpoint to a name that is already saved.
# words: draft
ENDPOINT_DUPLICATE_ID: Sentence = _i.Word("ENDPOINT_DUPLICATE_ID", "An endpoint with that name already exists.")

# Someone referenced a custom endpoint ID that does not exist.
# words: draft
ENDPOINT_NOT_FOUND: Sentence = _i.Word("ENDPOINT_NOT_FOUND", "Endpoint not found.")

# Keychain could not be opened on this Mac.
# words: draft
KEYCHAIN_UNAVAILABLE: Sentence = _i.Word("KEYCHAIN_UNAVAILABLE", "Couldn’t access your computer’s Keychain.")

# Reasons shown when testing a custom endpoint fails.
# words: draft
ENDPOINT_REDIRECT_REFUSED: Part = _i.Word("ENDPOINT_REDIRECT_REFUSED", "Endpoint redirected the request")
# words: draft
ENDPOINT_TIMEOUT: Part = _i.Word("ENDPOINT_TIMEOUT", "Request timed out")
# words: draft
ENDPOINT_UNREACHABLE: Part = _i.Word("ENDPOINT_UNREACHABLE", "Couldn’t connect")
# words: draft
ENDPOINT_BAD_RESPONSE: Part = _i.Word("ENDPOINT_BAD_RESPONSE", "Unexpected response")


# words: draft
def endpoint_test_failed(reason: str) -> Sentence:
    return _i.t("endpoint_test_failed", "Endpoint test failed: {reason}. Key stays saved.", reason=reason)


# ------------------------------------------------------------- notifications


# A command sends data over the network or publishes a package.
# words: draft
def sends_data(host: str | None) -> Line:
    return _i.t("sends_data", "Sends data to {host}", host=host) if host else _i.t("sends_data.2", "Sends data to a remote host")


# A command deletes files, when the exact paths are not known ahead of time.
# words: draft
DELETES_FILES: Line = _i.Word("DELETES_FILES", "Deletes files")

# A command overwrites files on disk.
# words: draft
OVERWRITES_FILES: Line = _i.Word("OVERWRITES_FILES", "Overwrites files")


# Coalesced alert when multiple sessions need a decision or hit a problem.
# words: draft
def many_need_you(number: int) -> Line:
    return _i.t("many_need_you.2", "{count} {value} you", count=count(number, 'more session'), value=_i.tn("many_need_you", number, {"one": "needs", "other": "need"}))


# Coalesced alert when multiple sessions finish ready for review.
# words: draft
def many_ready(number: int) -> Line:
    return _i.t("many_ready", "{count} ready", count=count(number, 'session'))


# ------------------------------------------------------- external agents (MCP)


# Shown in Needs you when an external agent asks Hypergravity to merge a branch.
# words: draft
def external_bring_in(branch: str) -> Line:
    return _i.t("external_bring_in", "Waiting to merge {branch} for an external agent", branch=branch)


# Someone answered an external MCP request that is no longer open.
# words: draft
NO_SUCH_EXTERNAL_REQUEST: Sentence = _i.Word("NO_SUCH_EXTERNAL_REQUEST", "This request is no longer waiting for an answer.")

# An external agent called bring_in on a folder without a matching session or copy.
# words: draft
NO_SESSION_FOR_COPY: Sentence = _i.Word("NO_SESSION_FOR_COPY", "No session or copy exists for this folder.")

# Someone sent a blank answer for an external ask_person request.
# words: draft
EMPTY_EXTERNAL_ANSWER: Sentence = _i.Word("EMPTY_EXTERNAL_ANSWER", "Enter an answer.")

# Someone sent an invalid or missing decision for an external bring_in request.
# words: draft
BAD_EXTERNAL_DECISION: Sentence = _i.Word("BAD_EXTERNAL_DECISION", "Choose approve or reject.")

# An external agent asked to merge a session while the agent is still running.
# words: draft
STOP_BEFORE_MERGE: Sentence = _i.Word("STOP_BEFORE_MERGE", "The agent is still working. Stop it or wait for it to finish before merging.")

# An external agent asked to merge a session that is already on its target branch.
# words: draft
ALREADY_ON_TARGET: Sentence = _i.Word("ALREADY_ON_TARGET", "This session is already on its target branch.")


# Shown by `hyg status` when push alerts are ready for paired iPhones.
# words: draft
def push_ready(phones: int) -> Sentence:
    return _i.t("push_ready", "Push alerts ready for {count}.", count=count(phones, 'iPhone'))


# Shown by `hyg status` when paired iPhones exist but push alerts cannot send yet.
# words: draft
PUSH_WAITING: Sentence = _i.Word("PUSH_WAITING", "Push alerts waiting for the relay.")


# ------------------------------------------------------------- project page

# Someone tried to start Git in a folder that already has it.
# words: draft
ALREADY_HAS_GIT: Sentence = _i.Word("ALREADY_HAS_GIT", "This folder already uses Git.")

# Someone tried to start Git in the home folder or above it.
# words: draft
CANNOT_INIT_HERE: Sentence = _i.Word("CANNOT_INIT_HERE", "Can’t set up Git in this folder.")

# Someone tried to restore a checkpoint while an agent is working in that folder.
# words: draft
PROJECT_BUSY: Sentence = _i.Word("PROJECT_BUSY", "An agent is working in this folder. Stop it first.")

# Someone tried to restore a checkpoint while a merge is queued or running in that folder.
# words: draft
MERGE_IN_PROGRESS: Sentence = _i.Word("MERGE_IN_PROGRESS", "A merge is already in progress in this folder. Wait for it to finish.")

# Someone tried to start an agent run or merge while a checkpoint restore is running in that folder.
# words: draft
RESTORE_IN_PROGRESS: Sentence = _i.Word("RESTORE_IN_PROGRESS", "Restoring a checkpoint in this folder. Wait for it to finish.")

# A checkpoint ID was not found in the project.
# words: draft
NO_SUCH_CHECKPOINT: Sentence = _i.Word("NO_SUCH_CHECKPOINT", "Checkpoint not found.")

# ------------------------------------------------------------- list organization

# Tried to archive a session while the agent, checks, or a merge are still running.
# words: draft
STOP_BEFORE_ARCHIVE: Sentence = _i.Word("STOP_BEFORE_ARCHIVE", "Stop this session before archiving it.")

# Tried to delete a session after a merge entered its final steps into main.
# words: draft
MERGE_IN_PROGRESS: Sentence = _i.Word("MERGE_IN_PROGRESS.2", "Wait for the merge into main to finish before deleting.")

# Tried to undo a deletion after the grace period or after a restart purged the session.
# words: draft
CANNOT_RESTORE_SESSION: Sentence = _i.Word("CANNOT_RESTORE_SESSION", "This session can no longer be restored.")

# Tried to snooze a session with a past or invalid timestamp.
# words: draft
BAD_LATER_TIME: Sentence = _i.Word("BAD_LATER_TIME", "Choose a future time, or until it needs you.")

# ------------------------------------------------------------- into main

# A Git hook needs approval before it can run.
# words: draft
def hook_runs(name: str, command: str | None) -> Line:
    return _i.t("hook_runs", "Hook {name} runs `{command}`", name=name, command=command) if command else _i.t("hook_runs.2", "Hook {name} will run", name=name)


# Button that saves a hook file's SHA-256 hash for this project.
# words: draft
TRUST_HOOK: Button = _i.Word("TRUST_HOOK", "Allow hook")

# A previously approved Git hook changed on disk.
# words: draft
HOOK_CHANGED: Sentence = _i.Word("HOOK_CHANGED", "This hook changed since you allowed it.")

# Host CLI errors and pull request watch messages.
# words: draft
HOST_NO_REMOTE: Sentence = _i.Word("HOST_NO_REMOTE", "No supported host is set up for this project. Choose GitHub, GitLab, or Forgejo.")

# words: draft
HOST_HEAD_REQUIRED: Sentence = _i.Word("HOST_HEAD_REQUIRED", "Reload the pull request before running this action.")


# words: draft
def host_not_signed_in(name: str, typed: str) -> Sentence:
    return _i.t("host_not_signed_in", "Not signed in to {name}. Run `{typed}` in Terminal.", name=name, typed=typed)


# words: draft
def host_not_installed(name: str, cli: str) -> Sentence:
    return _i.t("host_not_installed", "{name} CLI `{cli}` isn’t installed on your computer.", name=name, cli=cli)


# words: draft
def host_request_not_found(name: str, number: int) -> Sentence:
    return _i.t("host_request_not_found", "Pull request {number} wasn’t found on {name}.", number=number, name=name)


# words: draft
def host_issue_not_found(name: str, number: int) -> Sentence:
    return _i.t("host_issue_not_found", "Issue {number} wasn’t found on {name}.", number=number, name=name)


# words: draft
def host_head_moved(number: int) -> Sentence:
    return _i.t("host_head_moved", "Pull request {number} changed on the host, so nothing was done. Review the updated state.", number=number)


# words: draft
def host_action_failed(name: str, action: str, detail: str) -> Sentence:
    cleaned = clean_said(detail).rstrip(".…")
    if not cleaned:
        return _fit_sentence(_i.t("host_action_failed", "{name} couldn’t {action}", name=name, action=action))
    return _fit_sentence(_i.t("host_action_failed.2", "{name} couldn’t {action}: {cleaned}", name=name, action=action, cleaned=cleaned))


# words: draft
def host_auto_merge_unsupported(name: str, cli: str) -> Sentence:
    return _i.t("host_auto_merge_unsupported", "{name} auto-merge isn’t available through `{cli}`. Open the pull request on {name} to turn it on.", name=name, cli=cli)


# words: draft
def host_ready_unsupported(name: str, cli: str) -> Sentence:
    return _i.t("host_ready_unsupported", "Marking a draft pull request ready isn’t available through `{cli}`. Open it on {name}.", cli=cli, name=name)


# words: draft
def host_reply_unsupported(name: str, cli: str) -> Sentence:
    return _i.t("host_reply_unsupported", "Replying to review comments isn’t available through `{cli}`. Open the pull request on {name}.", cli=cli, name=name)


# words: draft
def host_account_mismatch(name: str, account: str, active: str | None, typed: str) -> Sentence:
    if active:
        return _fit_sentence(_i.t("host_account_mismatch", "Signed in to {name} as {active}, not {account}. Switch accounts in Terminal, or run `{typed}`", name=name, active=active, account=account, typed=typed))
    return _fit_sentence(_i.t("host_account_mismatch.2", "Couldn’t confirm you’re signed in to {name} as {account}. Run `{typed}` in Terminal", name=name, account=account, typed=typed))


# words: draft
def host_request_fetch_failed(name: str, number: int) -> Sentence:
    return _i.t("host_request_fetch_failed", "Couldn’t fetch pull request {number} from {name}. Nothing was opened.", number=number, name=name)


# words: draft
HOST_SCRUB_FAILED: Sentence = _i.Word("HOST_SCRUB_FAILED", "Couldn’t check this project for secrets. Nothing was shown or sent.")


# words: draft
def host_secret_scan_failed(what: str, where: str) -> Sentence:
    return _i.t("host_secret_scan_failed", "Couldn’t scan the {what} {where} for secrets. Nothing was sent.", what=what, where=where)


# words: draft
def host_secret_in_text(what: str, where: str) -> Sentence:
    return _i.t("host_secret_in_text", "The {what} {where} may contain secrets. Nothing was sent. Remove them, then try again.", what=what, where=where)


# words: draft
def host_invalid_reply(cli: str) -> Sentence:
    return _i.t("host_invalid_reply", "Couldn’t read the reply from `{cli}`.", cli=cli)


# words: draft
def host_missing_field(what: str) -> Sentence:
    return _i.t("host_missing_field", "Enter {what} before sending.", what=what)


# words: draft
@_i.english
def pr_watch_message(
    number: int,
    round_number: int,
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
        f"Watch round {round_number}."
    )
    return "\n\n".join(sections)


# Queue row while an agent resolves a clash during a batch merge.
# words: draft
def resolving_clash(number: int) -> Line:
    return _i.t("resolving_clash", "Resolving clash, round {number}", number=number)


# Shown when a batch merge stops because a landed session lost lines in the target branch.
# words: draft
def batch_halted_lost(lines: int, branch: str | None) -> Sentence:
    verb = _i.tn("batch_halted_lost", lines, {"one": "is", "other": "are"})
    where = _i.t("batch_halted_lost.2", "from {branch}", branch=branch) if branch else _i.t("batch_halted_lost.3", "after merge")
    return _fit_sentence(_i.t("batch_halted_lost.4", "Merge queue stopped because {count} {verb} missing {where}.", count=count(lines, 'line'), verb=verb, where=where))


# Batch merge queue validation errors.
# words: draft
BATCH_ALREADY_RUNNING: Sentence = _i.Word("BATCH_ALREADY_RUNNING", "A merge queue is already running for this project.")

# words: draft
BATCH_EMPTY: Sentence = _i.Word("BATCH_EMPTY", "Select at least 1 session to merge.")

# words: draft
BATCH_TARGET_CHANGED: Sentence = _i.Word("BATCH_TARGET_CHANGED", "The target branch changed, so nothing was queued.")

# words: draft
BATCH_NOT_ELIGIBLE: Sentence = _i.Word("BATCH_NOT_ELIGIBLE", "One or more sessions aren’t ready to merge.")

# words: draft
BATCH_STATE_CHANGED: Sentence = _i.Word("BATCH_STATE_CHANGED", "Session state changed, so nothing was queued.")

BATCH_FILES_CHANGED: Sentence = _i.Word("BATCH_FILES_CHANGED", "The files changed while waiting to merge.")  # words: draft
BATCH_CHECK_FAILED: Line = _i.Word("BATCH_CHECK_FAILED", "Checks failed after merging changes")  # words: draft
BATCH_NOT_MERGED: Line = _i.Word("BATCH_NOT_MERGED", "Queue stopped, changes kept in the copy")  # words: draft
BATCH_UNPROVEN: Line = _i.Word("BATCH_UNPROVEN", "Couldn’t verify every line after the merge")  # words: draft

# ------------------------------------------------------------- pacing and limits


# Task-level pacing note when a subscription is ahead of pace.
# words: draft
def advice_saving(recommended: str, plan_name: str, until: str | None) -> Line:
    if until:
        return _i.t("advice_saving", "Suggesting {recommended} for small fixes until {value}", recommended=recommended, value=until.removeprefix('at '))
    return _i.t("advice_saving.2", "Suggesting {recommended} for small fixes while {plan_name} catches up", recommended=recommended, plan_name=plan_name)


# Task-level pacing note when a subscription limit is reached.
# words: draft
def advice_used_up(recommended: str, plan_name: str, until: str | None) -> Line:
    if until:
        return _i.t("advice_used_up", "{plan_name} limit resets {until}, suggesting {recommended} for small fixes", plan_name=plan_name, until=until, recommended=recommended)
    return _i.t("advice_used_up.2", "{plan_name} limit reached, suggesting {recommended} for small fixes", plan_name=plan_name, recommended=recommended)


# Task-level pacing note when a subscription has room.
# words: draft
def advice_plenty(plan_name: str) -> Line:
    return _i.t("advice_plenty", "{plan_name} has room for long work", plan_name=plan_name)


# Quiet button beside `Use Codex` for starting fresh with agreed goal and progress.
CLEAN_HANDOVER: Button = _i.Word("CLEAN_HANDOVER", "Clean handover")  # words: draft


# Shown while switching a session to another agent.
# words: draft
def handing_over(name: str, step: str | None) -> Line:
    return _i.t("handing_over", "Handing over to {name} at {step}", name=name, step=step) if step else _i.t("handing_over.2", "Handing over to {name}", name=name)


# Transcript line recorded when handing work over to another agent.
# words: draft
def hand_over_message(name: str, step: str | None, kept_attempts: int, *, clean: bool) -> Line:
    if clean:
        return _i.t("hand_over_message", "Started clean with {name}, kept agreed goal", name=name)
    if step and kept_attempts:
        return _i.t("hand_over_message.2", "Handed over to {name} at {step}, kept {count}", name=name, step=step, count=count(kept_attempts, 'attempt'))
    if step:
        return _i.t("hand_over_message.3", "Handed over to {name} at {step}", name=name, step=step)
    if kept_attempts:
        return _i.t("hand_over_message.4", "Handed over to {name}, kept goal and {count}", name=name, count=count(kept_attempts, 'failed attempt'))
    return _i.t("hand_over_message.5", "Handed over to {name}", name=name)


# Shown when handing work over fails and the original agent remains active.
# words: draft
def hand_over_failed(name: str) -> Sentence:
    return _i.t("hand_over_failed", "Couldn’t hand over to {name}. Files are unchanged. Try again or pick another agent.", name=name)


# --------------------------------------------------------------- first start

# Starter sentences shown below the message box before the first session message.
# Labels are capped at 46 characters and never end with a period.


# words: draft
def continue_uncommitted(files: int) -> Part:
    label = _i.t("continue_uncommitted", "Continue with my {count}", count=count(files, 'uncommitted change'))
    return label if len(label) <= 46 else _i.t("continue_uncommitted.2", "Continue with my uncommitted changes")


# words: draft
@_i.english
def continue_uncommitted_prompt(files: int) -> Message:
    return f"Review my {count(files, 'uncommitted change')} in this folder and help finish what is left."


# words: draft
STARTER_LABELS: dict[str, Part] = {
    "web_colors": _i.Word("STARTER_LABELS", "Change the colors on the main page"),
    "web_mobile": _i.Word("STARTER_LABELS.2", "Make this page work better on a phone"),
    "web_overview": _i.Word("STARTER_LABELS.3", "Explain how this site is put together"),
    "checks": _i.Word("STARTER_LABELS.4", "Explain why a check fails"),
    "tests": _i.Word("STARTER_LABELS.5", "Add tests for the newest changes"),
    "overview": _i.Word("STARTER_LABELS.6", "Explain how this project works"),
    "empty_web": _i.Word("STARTER_LABELS.7", "Create a small website here"),
    "empty_python": _i.Word("STARTER_LABELS.8", "Start a Python script in this folder"),
    "empty_project": _i.Word("STARTER_LABELS.9", "Set up a new project here"),
    "summarize": _i.Word("STARTER_LABELS.10", "Summarize the files in this folder"),
    "organize": _i.Word("STARTER_LABELS.11", "Clean up and organize these files"),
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
DELETED_SESSION: Part = _i.Word("DELETED_SESSION", "Deleted session")


# Recorded in outcomes when files are restored to an earlier snapshot.
# words: draft
def reverted_files(files: int) -> str:
    return _i.t("reverted_files", "Reverted {count}", count=count(files, 'file'))


# ------------------------------------------------------ web, tools, and skills

# Approval line prefix after reading untrusted external content.
# words: draft
def after_reading(source: str, action: str) -> Line:
    if not source:
        return action
    lowered = action[:1].lower() + action[1:] if len(action) >= 2 and action[0].isupper() and action[1].islower() else action
    return _i.t("after_reading", "After reading {source}: {lowered}", source=source, lowered=lowered)


# It wants to run an MCP tool on a configured server.
# words: draft
def wants_to_run_tool(tool: str | None, server: str | None) -> Line:
    name = _i.t("wants_to_run_tool", "`{tool}`", tool=tool) if tool else _i.t("wants_to_run_tool.2", "a tool")
    return _i.t("wants_to_run_tool.3", "Waiting to run {name} on {server}", name=name, server=server) if server else _i.t("wants_to_run_tool.4", "Waiting to run {name}", name=name)


# It wants to inspect an MCP tool definition.
# words: draft
def wants_to_check_tool(tool: str | None) -> Line:
    return _i.t("wants_to_check_tool", "Waiting to check tool `{tool}`", tool=tool) if tool else _i.t("wants_to_check_tool.2", "Waiting to check a tool")


# It wants to read a skill definition or search skills.
# words: draft
def wants_to_load_skill(skill: str | None) -> Line:
    return _i.t("wants_to_load_skill", "Waiting to load skill `{skill}`", skill=skill) if skill else _i.t("wants_to_load_skill.2", "Waiting to load a skill")


# Active step line when inspecting an MCP tool definition.
# words: draft
def checks_tool(tool: str | None) -> Line:
    return _i.t("checks_tool", "Checking tool {tool}", tool=tool) if tool else _i.t("checks_tool.2", "Checking tool")


# Active step line when calling an MCP tool on a server.
# words: draft
def uses_on(tool: str | None, server: str | None) -> Line:
    name = tool or _i.t("uses_on", "a tool")
    return _i.t("uses_on.2", "Using {name} on {server}", name=name, server=server) if server else _i.t("uses_on.3", "Using {name}", name=name)


# Active step line when loading a skill.
# words: draft
def loads_skill(skill: str | None) -> Line:
    return _i.t("loads_skill", "Loading skill {skill}", skill=skill) if skill else _i.t("loads_skill.2", "Loading skill")


# Note shown on external agents after taint.
# words: draft
OUTSIDE_COMMANDS_NOTE: Sentence = _i.Word("OUTSIDE_COMMANDS_NOTE", "Commands already started by this agent may finish.")

# Button clearing session taint.
# words: draft
RESET_CARE: Button = _i.Word("RESET_CARE", "Restore mode")

# Confirmation heading for clearing session taint.
# words: draft
RESET_CARE_QUESTION: Question = _i.Word("RESET_CARE_QUESTION", "Restore session mode?")

# Confirmation detail for clearing session taint.
# words: draft
RESET_CARE_NOTE: Sentence = _i.Word("RESET_CARE_NOTE", "Commands and sends follow your session mode again.")

# Shown when a web tool is called while web access is disabled.
# words: draft
WEB_DISABLED: Sentence = _i.Word("WEB_DISABLED", "Web access is turned off. Turn it on under This computer, Tools.")

# Shown when a web tool is blocked in Ask or Plan mode.
# words: draft
WEB_READ_ONLY: Sentence = _i.Word("WEB_READ_ONLY", "Web access isn’t allowed in Ask or Plan mode.")

# Shown when connected to an older Mac helper without Tools routes.
# words: draft
UPDATE_FOR_TOOLS: Sentence = _i.Word("UPDATE_FOR_TOOLS", "Update Hypergravity on your computer to manage web access, MCP servers, and skills.")


# Error line when one MCP server fails to start while others remain usable.
# words: draft
def server_did_not_start(name: str) -> Sentence:
    return _i.t("server_did_not_start", "{name} couldn’t start. Other MCP servers still work.", name=name)


# Boundary note shown on external agents describing what taint protection covers.
# words: draft
ACP_SETTINGS: Sentence = _i.Word("ACP_SETTINGS", "This agent’s own permission rules can allow actions before Hypergravity sees them.")  # words: draft
EXTERNAL_TAINT_BOUNDARY: Sentence = (
    _i.Word("EXTERNAL_TAINT_BOUNDARY", "Hypergravity checks every tool call it handles. Built-in actions or commands already started by this agent can’t be stopped mid-turn.")
)


# ------------------------------------------------------------- project actions

# `t3.json` exists and cannot be parsed as a valid object with a `scripts` list.
# words: draft
BAD_T3_JSON: Sentence = _i.Word("BAD_T3_JSON", "Couldn’t read t3.json. Fix it before adding an action.")

# `t3.json` already contains the maximum of 50 scripts.
# words: draft
TOO_MANY_ACTIONS: Sentence = _i.Word("TOO_MANY_ACTIONS", "t3.json already has 50 actions. Remove one before adding another.")

# An action preview URL is not a valid http:// or https:// address.
# words: draft
BAD_PREVIEW_URL: Sentence = _i.Word("BAD_PREVIEW_URL", "Enter a valid http:// or https:// preview URL.")

# An action name or command is empty or invalid.
# words: draft
BAD_ACTION_FIELDS: Sentence = _i.Word("BAD_ACTION_FIELDS", "Enter a name and command for the action.")

# ------------------------------------------------------------- terminal

# A paired phone tried to open or control a terminal without explicit Mac approval.
# words: draft
TERMINAL_NOT_ALLOWED: Sentence = _i.Word("TERMINAL_NOT_ALLOWED", "Terminal access isn’t enabled for this device.")

# A session already reached the active terminal cap.
# words: draft
TOO_MANY_TERMINALS: Sentence = _i.Word("TOO_MANY_TERMINALS", "At most 12 terminals can run in one session. Close one first.")

# ----------------------------------------------------------------- night shift

# words: draft
NIGHT_POWER_LABELS: dict[str, Part] = {
    "ac": _i.Word("NIGHT_POWER_LABELS", "plugged in"),
    "battery": _i.Word("NIGHT_POWER_LABELS.2", "on battery"),
    "unknown": _i.Word("NIGHT_POWER_LABELS.3", "power unknown"),
}

# words: draft
NIGHT_THERMAL_LABELS: dict[str, Part] = {
    "nominal": _i.Word("NIGHT_THERMAL_LABELS", "cool"),
    "fair": _i.Word("NIGHT_THERMAL_LABELS.2", "slightly warm"),
    "serious": _i.Word("NIGHT_THERMAL_LABELS.3", "warm"),
    "critical": _i.Word("NIGHT_THERMAL_LABELS.4", "too warm"),
    "unknown": _i.Word("NIGHT_THERMAL_LABELS.5", "heat unknown"),
}

# words: draft
NIGHT_DISK_UNREADABLE: Sentence = _i.Word("NIGHT_DISK_UNREADABLE", "Can’t check free disk space, waiting before starting.")

# words: draft
NIGHT_POWER_UNKNOWN: Sentence = _i.Word("NIGHT_POWER_UNKNOWN", "Can’t confirm AC power, running 1 task at a time.")

# words: draft
NIGHT_THERMAL_CRITICAL: Sentence = _i.Word("NIGHT_THERMAL_CRITICAL", "Computer too warm, waiting to cool down.")

# words: draft
NIGHT_THERMAL_SERIOUS: Sentence = _i.Word("NIGHT_THERMAL_SERIOUS", "Computer is warm, running 1 task at a time.")

# words: draft
NIGHT_THERMAL_UNKNOWN: Sentence = _i.Word("NIGHT_THERMAL_UNKNOWN", "Can’t read computer heat level, running 1 task at a time.")

# words: draft
NIGHT_LOW_MEMORY: Sentence = _i.Word("NIGHT_LOW_MEMORY", "Low memory, waiting to start the next task.")

# words: draft
NIGHT_LOW_MEMORY_LOCAL_PAUSED: Sentence = (
    _i.Word("NIGHT_LOW_MEMORY_LOCAL_PAUSED", "Low memory, pausing models on this computer and running 1 task at a time.")
)

# words: draft
NIGHT_MEMORY_TIGHT: Sentence = _i.Word("NIGHT_MEMORY_TIGHT", "Low memory, running 1 task at a time.")

# words: draft
NIGHT_MEMORY_UNKNOWN: Sentence = _i.Word("NIGHT_MEMORY_UNKNOWN", "Can’t read memory usage, running 1 task at a time.")

# words: draft
NIGHT_MAC_IN_USE: Sentence = _i.Word("NIGHT_MAC_IN_USE", "Computer is in use, waiting until idle.")

# words: draft
NIGHT_MAC_IN_USE_ONE: Sentence = _i.Word("NIGHT_MAC_IN_USE_ONE", "Computer is in use, running 1 task at a time.")

# words: draft
NIGHT_IDLE_UNREADABLE: Sentence = _i.Word("NIGHT_IDLE_UNREADABLE", "Can’t check computer activity, waiting until idle.")

# words: draft
NIGHT_IDLE_UNKNOWN: Sentence = _i.Word("NIGHT_IDLE_UNKNOWN", "Can’t check computer activity, running 1 task at a time.")

# words: draft
NIGHT_ACTIVITY_IN_USE: Part = _i.Word("NIGHT_ACTIVITY_IN_USE", "in use")

# words: draft
NIGHT_ACTIVITY_UNKNOWN: Part = _i.Word("NIGHT_ACTIVITY_UNKNOWN", "activity unknown")

# words: draft
NIGHT_MEMORY_PART_UNKNOWN: Part = _i.Word("NIGHT_MEMORY_PART_UNKNOWN", "memory unknown")


def _night_gb(value: float) -> str:
    return _i.number(value, ",.0f") if value >= 99.95 else _i.number(value, ".1f")


def _night_floor_gb(value: float) -> str:
    if value >= 99.95:
        if abs(value - round(value)) < 1e-9:
            return _i.number(value, ",.0f")
        return _i.number(value, ",.6f", trim=True)
    one_decimal = _i.number(value, ".1f")
    if abs(value - round(value, 1)) < 1e-9:
        return one_decimal
    # Keep extra precision so non-tenth floors like 4.96 or 4.91 never round onto free_gb.
    return _i.number(value, ".6f", trim=True)


# words: draft
def night_disk_low(free_gb: float, floor_gb: float) -> Sentence:
    return (
        _i.t("night_disk_low", "Free disk space fell to {_night_gb} GB, minimum is {_night_floor_gb} GB.", _night_gb=_night_gb(free_gb), _night_floor_gb=_night_floor_gb(floor_gb))
    )


# words: draft
def night_on_battery(percent: int | None) -> Sentence:
    if percent is None:
        return _i.t("night_on_battery", "Computer unplugged, running on battery.")
    return _i.t("night_on_battery.2", "Computer unplugged, battery at {percent}%.", percent=percent)


# words: draft
def night_battery_label(percent: int | None) -> Part:
    return _i.t("night_battery_label", "battery {percent}%", percent=percent) if percent is not None else __getattr__("NIGHT_POWER_LABELS")["battery"]


# words: draft
def night_idle_label(seconds: float) -> Part:
    return _i.t("night_idle_label", "idle {span}", span=span(seconds // 60 * 60 if seconds >= 60 else seconds))


# words: draft
def night_memory_label(available_gb: float) -> Part:
    return _i.t("night_memory_label", "{_night_gb} GB memory free", _night_gb=_night_gb(available_gb))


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
        disk_part = _i.t("night_power_summary", "Free disk space unknown (minimum {_night_floor_gb} GB)", _night_floor_gb=_night_floor_gb(disk_floor_gb))
    else:
        disk_part = (
            _i.t("night_power_summary.2", "{_night_gb} GB free disk space (minimum {_night_floor_gb} GB)", _night_gb=_night_gb(disk_free_gb), _night_floor_gb=_night_floor_gb(disk_floor_gb))
        )
    parts = [disk_part, power_part, thermal_part]
    if memory_part:
        parts.append(memory_part)
    parts.append(activity_part)
    return _i.listed(parts)


# words: draft
NIGHT_NEEDS_GIT: Sentence = _i.Word("NIGHT_NEEDS_GIT", "Night shift requires a Git project so each task runs in its own copy.")

# words: draft
NIGHT_NOT_TOUCHED: tuple[str, ...] = (
    _i.Word("NIGHT_NOT_TOUCHED", "Merges into main"),
    _i.Word("NIGHT_NOT_TOUCHED.2", "Pushes and PR replies"),
    _i.Word("NIGHT_NOT_TOUCHED.3", "Secret files (.env)"),
    _i.Word("NIGHT_NOT_TOUCHED.4", "Folders without Git"),
)

# words: draft
NIGHT_FIT_FREE: Part = _i.Word("NIGHT_FIT_FREE", "Free on this computer")

# words: draft
NIGHT_FIT_UNKNOWN: Part = _i.Word("NIGHT_FIT_UNKNOWN", "Fits, limit unknown")

# words: draft
NIGHT_WAIT_LIMIT: Part = _i.Word("NIGHT_WAIT_LIMIT", "Waiting, near limit")

# words: draft
NIGHT_WAIT_NO_AGENT: Part = _i.Word("NIGHT_WAIT_NO_AGENT", "No agent available in time")


# words: draft
def night_fit_used(usage: str) -> Part:
    return _i.t("night_fit_used", "Fits, {usage}", usage=usage)  # words: draft


# words: draft
def night_wait_reset(agent_name: str, when: str | None) -> Part:
    return _i.t("night_wait_reset", "{agent_name} limit resets {when}", agent_name=agent_name, when=when) if when else _i.t("night_wait_reset.2", "{agent_name} limit reached", agent_name=agent_name)


# words: draft
def night_wait_time(morning_label: str) -> Part:
    return _i.t("night_wait_time", "Not enough time before {morning_label}", morning_label=morning_label)


# words: draft
NIGHT_RESUMED_AFTER_RESTART: Sentence = _i.Word("NIGHT_RESUMED_AFTER_RESTART", "Resumed after restart, kept saved changes in a copy.")

# words: draft
NIGHT_NO_CHANGES: Part = _i.Word("NIGHT_NO_CHANGES", "Answered, no file changes")

# words: draft
NIGHT_NO_CHECKS_CHOSEN: Part = _i.Word("NIGHT_NO_CHECKS_CHOSEN", "no checks chosen")

# words: draft
NIGHT_CHECKS_NOT_RUN: Part = _i.Word("NIGHT_CHECKS_NOT_RUN", "checks not run")

# words: draft
NIGHT_NO_CLASH: Part = _i.Word("NIGHT_NO_CLASH", "no clash")

# words: draft
NIGHT_HAS_CLASH: Part = _i.Word("NIGHT_HAS_CLASH", "clashes with main")

# words: draft
NIGHT_CLASH_UNKNOWN: Part = _i.Word("NIGHT_CLASH_UNKNOWN", "clash not checked")

# words: draft
NIGHT_CHECKS_UNVERIFIED: Sentence = _i.Word("NIGHT_CHECKS_UNVERIFIED", "Checks couldn’t finish after restart. Review the copy before continuing.")

# words: draft
NIGHT_STOPPED_BY_USER: Sentence = _i.Word("NIGHT_STOPPED_BY_USER", "Night shift stopped by you. Changes stayed in each copy.")

# words: draft
NIGHT_DISK_FULL_PAUSE: Sentence = _i.Word("NIGHT_DISK_FULL_PAUSE", "Not saved, the disk is full. Night shift paused and saved work stayed in each copy.")

# words: draft
NIGHT_MISSING_SESSION: Sentence = _i.Word("NIGHT_MISSING_SESSION", "Session or copy wasn’t found after restart.")

# words: draft
NIGHT_NOT_STARTED: Sentence = _i.Word("NIGHT_NOT_STARTED", "Shift paused before this task started.")

# words: draft
NIGHT_UNCOMMITTED_SAVED: Sentence = _i.Word("NIGHT_UNCOMMITTED_SAVED", "Stopped with uncommitted changes saved in its copy.")

# words: draft
NIGHT_NEEDS_REVIEW: Sentence = _i.Word("NIGHT_NEEDS_REVIEW", "Review this task’s copy before continuing.")

# words: draft
NIGHT_RESTRICTED_SANDBOX: Sentence = _i.Word("NIGHT_RESTRICTED_SANDBOX", "Night shift doesn’t allow unrestricted access.")

# words: draft
NIGHT_NO_TASKS: Sentence = _i.Word("NIGHT_NO_TASKS", "No tasks queued.")

# words: draft
NIGHT_ALREADY_RUNNING: Sentence = _i.Word("NIGHT_ALREADY_RUNNING", "Night shift is already running.")

# words: draft
NIGHT_NO_ACTIVE_SHIFT: Sentence = _i.Word("NIGHT_NO_ACTIVE_SHIFT", "Night shift isn’t running.")

# words: draft
NIGHT_PLAN_CHANGED: Sentence = _i.Word("NIGHT_PLAN_CHANGED", "The plan changed. Review it before starting.")

# words: draft
NIGHT_NO_REPORT: Sentence = _i.Word("NIGHT_NO_REPORT", "No report yet.")

# words: draft
NIGHT_TASK_NOT_FOUND: Sentence = _i.Word("NIGHT_TASK_NOT_FOUND", "Night task not found.")

# words: draft
ALWAYS_ALLOWED_HAS_SECRET: Sentence = _i.Word("ALWAYS_ALLOWED_HAS_SECRET", "Always-allowed commands can’t include secret values.")


# words: draft
def night_diff_counts(added: int, removed: int) -> Part:
    return _i.t("night_diff_counts", "+{max} -{max2}", max=max(0, added), max2=max(0, removed))


# words: draft
def night_report_alert(
    ready: int,
    needs_you: int,
    not_done: int,
    *,
    stop_reason: str | None = None,
    heading: bool = True,
) -> str:
    parts: list[str] = []
    if ready:
        parts.append(_i.t("night_report_alert", "{ready} ready", ready=ready))
    if needs_you:
        parts.append(_i.t("night_report_alert.3", "{needs_you} {value} you", needs_you=needs_you, value=_i.tn("night_report_alert.2", needs_you, {"one": "needs", "other": "need"})))
    if not_done:
        parts.append(_i.t("night_report_alert.4", "{not_done} not done", not_done=not_done))
    body = (_i.t("night_report_alert.5", "Last night: ") if heading else "") + (_i.listed(parts) if parts else _i.t("night_report_alert.6", "nothing finished"))
    if stop_reason:
        cleaned = _trim_sentence_words(clean_said(stop_reason), 80).rstrip(".")
        if cleaned:
            body = _i.t("night_report_alert.7", "{body}. {cleaned}.", body=body, cleaned=cleaned)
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
            return __getattr__("NIGHT_UNCOMMITTED_SAVED")
        if outcome == "interrupted":
            return _i.t("night_task_stopped", "Interrupted with uncommitted changes saved in its copy.")
    cleaned = clean_error(detail or "", 100).rstrip(".")
    if outcome == "turn_limit":
        return _i.t("night_task_stopped.2", "The agent stopped at its own limit of {cleaned} steps.", cleaned=cleaned) if cleaned else _i.t("night_task_stopped.3", "The agent stopped at its own step limit.")  # words: draft
    if outcome == "cut_off":
        return _i.t("night_task_stopped.4", "Answer cut off because it was too long.")
    if outcome == "stopped":
        return _i.t("night_task_stopped.5", "Stopped before finishing.")
    if outcome == "interrupted":
        return _i.t("night_task_stopped.6", "Cut off when Hypergravity closed on your computer.")
    if outcome == "empty":
        return _i.t("night_task_stopped.7", "Stopped without an answer.")
    if cleaned:
        return _fit_sentence(_i.t("night_task_stopped.8", "Stopped: {cleaned}", cleaned=cleaned))
    return _i.t("night_task_stopped.9", "Stopped with an error.")

# ------------------------------------------------------------- races

# Tried to start a race in a folder without Git.
# words: draft
RACE_NEEDS_GIT: Sentence = _i.Word("RACE_NEEDS_GIT", "Races require a Git project so each agent works in its own copy.")

# Tried to read or act on a race that does not exist.
# words: draft
NO_SUCH_RACE: Sentence = _i.Word("NO_SUCH_RACE", "This race wasn’t found.")

# Tried to pick a winner for a race that already has one.
# words: draft
RACE_ALREADY_DECIDED: Sentence = _i.Word("RACE_ALREADY_DECIDED", "A winner was already chosen for this race.")

# Tried to act on a session that is not part of the race.
# words: draft
SESSION_NOT_IN_RACE: Sentence = _i.Word("SESSION_NOT_IN_RACE", "This session isn’t part of this race.")

# Tried to remove losing copies before picking a winner.
# words: draft
RACE_NO_WINNER: Sentence = _i.Word("RACE_NO_WINNER", "Choose a winner before removing the other copy.")

# Tried to remove losing copies without confirmation.
# words: draft
RACE_CONFIRM_REMOVE: Sentence = _i.Word("RACE_CONFIRM_REMOVE", "Confirm before removing the other copy.")


# ------------------------------------------------------------- groups

# Tried to split a plan in a folder without Git.
# words: draft
GROUP_NEEDS_GIT: Sentence = _i.Word("GROUP_NEEDS_GIT", "Split plans require a Git project.")

# Tried to propose a split plan with fewer than 2 steps.
# words: draft
GROUP_NEEDS_STEPS: Sentence = _i.Word("GROUP_NEEDS_STEPS", "Splitting a plan requires at least 2 steps.")

# Tried to save or start a split plan without any parts.
# words: draft
GROUP_NO_PARTS: Sentence = _i.Word("GROUP_NO_PARTS", "Add at least 1 part before starting.")

# Tried to read or act on a split plan that does not exist.
# words: draft
NO_SUCH_GROUP: Sentence = _i.Word("NO_SUCH_GROUP", "This split plan wasn’t found.")

# Tried to edit or start a split plan after it already left draft state.
# words: draft
GROUP_ALREADY_STARTED: Sentence = _i.Word("GROUP_ALREADY_STARTED", "This split plan has already started.")

# Tried to merge a split plan that has not started yet.
# words: draft
GROUP_NOT_STARTED: Sentence = _i.Word("GROUP_NOT_STARTED", "Start this split plan before merging it.")

# Tried to merge a split plan that is already in the target branch.
# words: draft
GROUP_ALREADY_LANDED: Sentence = _i.Word("GROUP_ALREADY_LANDED", "This split plan is already in the target branch.")

# Tried to merge a split plan before all parts are ready.
# words: draft
GROUP_NOT_READY: Sentence = _i.Word("GROUP_NOT_READY", "Finish all parts before merging this split plan.")

# Tried to save or start a split plan whose dependencies form a cycle.
# words: draft
GROUP_CYCLE: Sentence = _i.Word("GROUP_CYCLE", "Part dependencies form a cycle. Fix the order before starting.")

# Tried to save or start a split plan referencing an unknown dependency.
# words: draft
GROUP_BAD_DEP: Sentence = _i.Word("GROUP_BAD_DEP", "A part depends on another part that wasn’t found.")

# Tried to save or start a split plan with duplicate part IDs.
# words: draft
GROUP_DUPLICATE_PART: Sentence = _i.Word("GROUP_DUPLICATE_PART", "Each part needs its own ID.")

# Tried to propose a split plan without a session or plan steps.
# words: draft
GROUP_NEED_SOURCE: Sentence = _i.Word("GROUP_NEED_SOURCE", "Choose a session or provide plan steps to split.")

# Tried to start a split plan whose target branch does not exist.
# words: draft
GROUP_BAD_TARGET: Sentence = _i.Word("GROUP_BAD_TARGET", "This target branch wasn’t found.")

# Tried to remove a part copy before the whole split plan merged into target.
# words: draft
GROUP_PART_STILL_IN_GROUP: Sentence = _i.Word("GROUP_PART_STILL_IN_GROUP", "Wait until the whole split plan is merged before removing this copy.")

# Tried to merge a single part directly into the target branch before the split plan merges.
# words: draft
GROUP_PART_LAND_BLOCKED: Sentence = _i.Word("GROUP_PART_LAND_BLOCKED", "Merge the whole split plan instead of merging this part alone.")

# Tried to start a split plan using a local model while no local engine is running.
# words: draft
GROUP_NO_LOCAL_ENGINE: Sentence = _i.Word("GROUP_NO_LOCAL_ENGINE", "The model runner on this computer isn’t running.")

# Tried to save or start a split plan with a secret in a part ID or target branch name.
# words: draft
GROUP_SECRET_IN_FIELD: Sentence = _i.Word("GROUP_SECRET_IN_FIELD", "Remove secret values from part IDs and branch names.")


# words: draft
def group_agent_not_ready(name: str) -> Sentence:
    return _i.t("group_agent_not_ready", "{name} isn’t ready to run a part.", name=name)


# words: draft
def group_draft_line(parts: int) -> Line:
    return _i.t("group_draft_line", "Draft, {count}", count=count(parts, 'part'))


# words: draft
def group_landed_line(parts: int, target: str) -> Line:
    return _i.t("group_landed_line", "All {parts} parts in {target}", parts=parts, target=target) if parts > 1 else _i.t("group_landed_line.2", "Merged into {target}", target=target)


# words: draft
def group_ready_line(parts: int) -> Line:
    return _i.t("group_ready_line", "All {parts} parts ready to merge", parts=parts) if parts > 1 else _i.t("group_ready_line.2", "Ready to merge")


# words: draft
def group_landing_line(target: str) -> Line:
    return _i.t("group_landing_line", "Merging into {target}", target=target)


# words: draft
def group_part_waiting(target: str) -> Line:
    return _i.t("group_part_waiting", "Waiting for split plan to merge into {target}", target=target)


# words: draft
def group_working_count(working: int) -> Part:
    return _i.t("group_working_count", "{working} working", working=working)


# words: draft
def group_waiting_for_memory(waiting: int) -> Part:
    return _i.t("group_waiting_for_memory", "{waiting} waiting for memory", waiting=waiting)


# words: draft
def group_waiting_for(waiting: int, blocker: str | None) -> Part:
    return _i.t("group_waiting_for", "{waiting} waiting for {blocker}", waiting=waiting, blocker=blocker) if blocker else _i.t("group_waiting_for.2", "{waiting} waiting", waiting=waiting)


# words: draft
def group_merged_count(merged: int) -> Part:
    return _i.t("group_merged_count", "{merged} ready", merged=merged)


# words: draft
def group_failed_count(failed: int) -> Part:
    return _i.t("group_failed_count", "{failed} stopped", failed=failed)


# words: draft
def group_clash_with(title: str, files: list[str]) -> Sentence:
    return _i.t("group_clash_with", "{title} clashes in {files_named}. Nothing was merged.", title=title, files_named=files_named(files))


# ------------------------------------------------------------- documents

# A document or table file could not be read or parsed.
# words: draft
DOC_UNREADABLE: Sentence = _i.Word("DOC_UNREADABLE", "Couldn’t open this file. It wasn’t changed on disk.")

# An archive uses a format that Hypergravity does not list, such as .7z or .rar.
# words: draft
ARCHIVE_UNSUPPORTED: Sentence = _i.Word("ARCHIVE_UNSUPPORTED", "Can’t read this archive format. Open it on your computer.")

# An archive could not be parsed because it is damaged or uses an unsupported method.
# words: draft
ARCHIVE_CORRUPT: Sentence = _i.Word("ARCHIVE_CORRUPT", "Couldn’t read this archive. Nothing was changed.")

# The requested item is not in the archive.
# words: draft
ARCHIVE_ENTRY_NOT_FOUND: Sentence = _i.Word("ARCHIVE_ENTRY_NOT_FOUND", "This item wasn’t found in the archive.")

# The requested archive item has an unsafe path, is a link, or is a special file.
# words: draft
ARCHIVE_ENTRY_UNSAFE: Sentence = _i.Word("ARCHIVE_ENTRY_UNSAFE", "This item isn’t safe to preview. Nothing was extracted.")

# The requested archive item is encrypted or password-protected.
# words: draft
ARCHIVE_ENTRY_ENCRYPTED: Sentence = _i.Word("ARCHIVE_ENTRY_ENCRYPTED", "This item is password-protected and can’t be previewed.")

# An archive item exceeds the safe preview size or compression ratio limit.
# words: draft
ARCHIVE_ENTRY_TOO_LARGE: Sentence = _i.Word("ARCHIVE_ENTRY_TOO_LARGE", "This item is too large to preview safely.")

# An archive item is binary or uses an unsupported encoding.
# words: draft
ARCHIVE_ENTRY_BINARY: Sentence = _i.Word("ARCHIVE_ENTRY_BINARY", "This item isn’t text and can’t be previewed.")

# The requested sheet does not exist in this table.
# words: draft
TABLE_BAD_SHEET: Sentence = _i.Word("TABLE_BAD_SHEET", "This sheet wasn’t found.")

# A CSV or TSV file is larger than 2 MB and cannot be opened as editable text.
# words: draft
CSV_TOO_LARGE_FOR_TEXT: Sentence = _i.Word("CSV_TOO_LARGE_FOR_TEXT", "Too large to edit as text.")

# An MCP App preview URI is missing, malformed, or does not use the ui:// scheme.
# words: draft
MCP_APP_BAD_URI: Sentence = _i.Word("MCP_APP_BAD_URI", "This preview address isn’t valid.")

# The MCP server named in an MCP App preview request does not exist.
# words: draft
MCP_APP_SERVER_NOT_FOUND: Sentence = _i.Word("MCP_APP_SERVER_NOT_FOUND", "This MCP server wasn’t found.")

# The MCP server named in an MCP App preview request is turned off.
# words: draft
MCP_APP_SERVER_DISABLED: Sentence = _i.Word("MCP_APP_SERVER_DISABLED", "Turn on this MCP server to load its preview.")

# The MCP server cannot serve the requested interactive preview right now.
# words: draft
MCP_APP_UNAVAILABLE: Sentence = _i.Word("MCP_APP_UNAVAILABLE", "Couldn’t load this interactive preview right now.")

# The requested ui:// URI does not match an enabled tool on that server.
# words: draft
MCP_APP_NOT_ALLOWED: Sentence = _i.Word("MCP_APP_NOT_ALLOWED", "This preview isn’t offered by an enabled tool on that MCP server.")

# The MCP App resource did not use text/html;profile=mcp-app with text content.
# words: draft
MCP_APP_BAD_MIME: Sentence = _i.Word("MCP_APP_BAD_MIME", "This preview resource isn’t an MCP App HTML page.")

# The MCP App HTML resource exceeds the 256 KB preview limit.
# words: draft
MCP_APP_TOO_LARGE: Sentence = _i.Word("MCP_APP_TOO_LARGE", "This preview is larger than 256 KB and wasn’t loaded.")

# A PDF cannot be read because it requires a password.
# words: draft
DOC_ENCRYPTED: Sentence = _i.Word("DOC_ENCRYPTED", "This PDF is password-protected.")

# An Office or OpenDocument file cannot be read because it requires a password.
# words: draft
DOC_FILE_ENCRYPTED: Sentence = _i.Word("DOC_FILE_ENCRYPTED", "This file is password-protected.")

# A PDF page contains no embedded or recognized text.
# words: draft
DOC_NO_TEXT: Sentence = _i.Word("DOC_NO_TEXT", "No readable text on this page.")

# The document helper binary is missing or cannot start.
# words: draft
NO_DOCS_HELPER: Sentence = _i.Word("NO_DOCS_HELPER", "Can’t read PDFs. A required component is missing or damaged.")

# The document helper binary stopped or returned an invalid reply.
# words: draft
DOC_HELPER_FAILED: Sentence = _i.Word("DOC_HELPER_FAILED", "Couldn’t read this PDF. The file is unchanged.")

# The document helper binary exceeded its timeout.
# words: draft
DOC_HELPER_TIMEOUT: Sentence = _i.Word("DOC_HELPER_TIMEOUT", "Reading this PDF timed out.")

# A document uses a format that reading, creating, or diffing does not support.
# words: draft
DOC_UNSUPPORTED: Sentence = _i.Word("DOC_UNSUPPORTED", "This document format isn’t supported.")

# A changed document could not be parsed for a structural comparison.
# words: draft
DOC_DIFF_UNCOMPARABLE: Line = _i.Word("DOC_DIFF_UNCOMPARABLE", "Changed, couldn’t compare contents")


# Active step line when running local OCR on a PDF page.
# words: draft
def running_ocr(page: int, file: str | None) -> Line:
    return _i.t("running_ocr", "Reading text from page {page} of {file}", page=page, file=file) if file else _i.t("running_ocr.2", "Reading text from page {page}", page=page)


# Structural document diff lines shown in Changes.
# words: draft
def doc_diff_unit_added(label: str) -> Line:
    return _i.t("doc_diff_unit_added", "{label}: added", label=label)


# words: draft
def doc_diff_unit_removed(label: str) -> Line:
    return _i.t("doc_diff_unit_removed", "{label}: removed", label=label)


# words: draft
def doc_diff_unit_changed(label: str) -> Line:
    return _i.t("doc_diff_unit_changed", "{label}: changed", label=label)


# words: draft
def doc_diff_changed_text(label: str, before: str, after: str) -> Line:
    return _i.t("doc_diff_changed_text", "{label}: changed “{before}” to “{after}”", label=label, before=before, after=after)


# words: draft
def doc_diff_added_text(label: str, text: str) -> Line:
    return _i.t("doc_diff_added_text", "{label}: added “{text}”", label=label, text=text)


# words: draft
def doc_diff_removed_text(label: str, text: str) -> Line:
    return _i.t("doc_diff_removed_text", "{label}: removed “{text}”", label=label, text=text)


# words: draft
def doc_diff_title_changed(label: str) -> Line:
    return _i.t("doc_diff_title_changed", "{label}: title changed", label=label)


# words: draft
def doc_diff_notes_changed(label: str) -> Line:
    return _i.t("doc_diff_notes_changed", "{label}: speaker notes changed", label=label)


# words: draft
def doc_diff_table_changed(label: str) -> Line:
    return _i.t("doc_diff_table_changed", "{label}: table changed", label=label)


# words: draft
def doc_diff_cell_changed(where: str, ref: str, before: str | None, after: str | None) -> Line:
    if before is None and after is None:
        return _i.t("doc_diff_cell_changed", "{where}: {ref} changed", where=where, ref=ref)
    if not before:
        return _i.t("doc_diff_cell_changed.2", "{where}: {ref} added “{after}”", where=where, ref=ref, after=after)
    if not after:
        return _i.t("doc_diff_cell_changed.3", "{where}: {ref} removed “{before}”", where=where, ref=ref, before=before)
    return _i.t("doc_diff_cell_changed.4", "{where}: {ref} changed “{before}” to “{after}”", where=where, ref=ref, before=before, after=after)

# Sparse checkout patterns require Git 2.35 or newer.
# words: draft
SPARSE_NEEDS_NEWER_GIT: Part = _i.Word("SPARSE_NEEDS_NEWER_GIT", "Sparse patterns need Git 2.35 or newer")

# Strict running-program check could not reach the engine.
# words: draft
ENGINE_UNAVAILABLE: Sentence = _i.Word("ENGINE_UNAVAILABLE", "Can’t check running programs right now. Try again shortly.")


# ------------------------------------------------------------- preview

# A booted simulator is already free when another simulator boot is requested.
# words: draft
def simulator_already_booted(name: str) -> Sentence:
    return _i.t("simulator_already_booted", "{name} is already running and available. Use it to save memory.", name=name)


# No iOS simulator or simctl tool is available on this Mac.
# words: draft
NO_SIMULATOR: Sentence = _i.Word("NO_SIMULATOR", "No iOS simulator is available on this computer.")

# Accessibility permission is missing when dispatching simulator taps or typing.
# words: draft
SIMULATOR_ACCESSIBILITY_MISSING: Sentence = (
    _i.Word("SIMULATOR_ACCESSIBILITY_MISSING", "Allow Accessibility for Hypergravity in System Settings to tap or type in the simulator.")
)

# The booted simulator window could not be found or did not respond to input.
# words: draft
SIMULATOR_NOT_RESPONDING: Sentence = _i.Word("SIMULATOR_NOT_RESPONDING", "Simulator isn’t responding.")

# Button allowing an exact external origin for this session.
# words: draft
ALLOW_SITE: Button = _i.Word("ALLOW_SITE", "Allow site")

# Button allowing a single risky or signed-in preview action without widening allowed origins.
# words: draft
ALLOW_ONCE: Button = _i.Word("ALLOW_ONCE", "Allow once")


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
                return _i.t("_shorten_origin", "{scheme}://…{value}", scheme=scheme, value=rest[-tail_len:])
    return "…" + origin[-(budget - 1) :]


def _fit_with_origin(prefix: str, origin: str, limit: int = 60) -> Line:
    full = _i.t("_fit_with_origin", "{prefix}{origin}", prefix=prefix, origin=origin).rstrip(".")
    if len(full) <= limit:
        return full
    budget = limit - len(prefix)
    if budget >= 8:
        return _i.t("_fit_with_origin.2", "{prefix}{_shorten_origin}", prefix=prefix, _shorten_origin=_shorten_origin(origin.rstrip('.'), budget)).rstrip(".")
    return _trim_words(full, limit).rstrip(".")


# Approval line for opening a non-project origin in Preview.
# words: draft
def wants_to_open_site(origin: str) -> Line:
    cleaned = origin.strip()
    if not cleaned:
        return _i.t("wants_to_open_site", "Waiting to open a site")
    return _fit_with_origin(_i.t("wants_to_open_site.2", "Waiting to open "), cleaned)


# Approval line for a risky or input action in Preview.
# words: draft
def wants_to_submit(action: str, origin: str | None = None) -> Line:
    act = action.strip() or _i.t("wants_to_submit", "continue")
    cleaned = (origin or "").strip()
    if not cleaned:
        text = _i.t("wants_to_submit.2", "Waiting to {act}", act=act)
        return _trim_words(text, 60).rstrip(".") if len(text) > 60 else text.rstrip(".")
    return _fit_with_origin(_i.t("wants_to_submit.3", "Waiting to {act} on ", act=act), cleaned)


# Approval line when looking at or capturing Preview while a sign-in is active.
# words: draft
def signed_in_look(origin: str | None = None) -> Line:
    cleaned = (origin or "").strip()
    if not cleaned:
        return _i.t("signed_in_look", "Waiting to view a signed-in page")
    return _fit_with_origin(_i.t("signed_in_look.2", "Waiting to view signed-in "), cleaned)


# Error when browser tools are called with no Mac Preview view attached.
# words: draft
OPEN_MAC_VIEW: Sentence = _i.Word("OPEN_MAC_VIEW", "Open Preview on your computer to use the browser.")

# Error when an attached Mac Preview view does not answer a browser_command in time.
# words: draft
BROWSER_TIMED_OUT: Sentence = _i.Word("BROWSER_TIMED_OUT", "Preview timed out.")

# Error when a preview address uses a disallowed scheme or non-project port.
# words: draft
PORT_REFUSED: Sentence = _i.Word("PORT_REFUSED", "Only apps started by this project can open here.")

# Error when a browser/simulator input action is attempted in Ask or Plan mode.
# words: draft
PREVIEW_READ_ONLY: Sentence = _i.Word("PREVIEW_READ_ONLY", "This browser action isn’t allowed in Ask or Plan mode.")

# Shown when a paired phone tries to fetch a proof captured while signed in.
# words: draft
PROOF_MAC_ONLY: Sentence = _i.Word("PROOF_MAC_ONLY", "Captured while signed in. View it on your computer.")

# Error when an external browser_look is attempted in Ask or Plan mode.
# words: draft
EXTERNAL_PREVIEW_READ_ONLY: Sentence = _i.Word("EXTERNAL_PREVIEW_READ_ONLY", "External sites can’t be opened in Ask or Plan mode.")

# Active step lines for Preview browser and simulator tools.
# words: draft
LOOKS_AT_PREVIEW: Line = _i.Word("LOOKS_AT_PREVIEW", "Looking at preview")
# words: draft
CHECKS_CONSOLE: Line = _i.Word("CHECKS_CONSOLE", "Checking browser console")
# words: draft
CHECKS_NETWORK: Line = _i.Word("CHECKS_NETWORK", "Checking browser network")
# words: draft
CLICKS_IN_PREVIEW: Line = _i.Word("CLICKS_IN_PREVIEW", "Clicking in preview")
# words: draft
TYPES_IN_PREVIEW: Line = _i.Word("TYPES_IN_PREVIEW", "Typing in preview")
# words: draft
TAKES_SCREENSHOT: Line = _i.Word("TAKES_SCREENSHOT", "Taking preview screenshot")
# words: draft
LOOKS_AT_SIMULATOR: Line = _i.Word("LOOKS_AT_SIMULATOR", "Looking at simulator")
# words: draft
TAPS_SIMULATOR: Line = _i.Word("TAPS_SIMULATOR", "Tapping simulator")
# words: draft
TYPES_IN_SIMULATOR: Line = _i.Word("TYPES_IN_SIMULATOR", "Typing in simulator")


# ------------------------------------------------------------- rights

# A paired device tried an action beyond its allowed rights.
# words: draft
INSUFFICIENT_RIGHTS: Sentence = _i.Word("INSUFFICIENT_RIGHTS", "This device doesn’t have permission for that. Change rights on your computer.")

# A guest tried an action outside its shared session.
# words: draft
GUEST_NO_ACCESS: Sentence = _i.Word("GUEST_NO_ACCESS", "Guest links only allow viewing and suggesting in that session.")

# An action is only available directly on the Mac running Hypergravity.
MAC_ONLY: Sentence = _i.Word("MAC_ONLY", "This can only be done on your computer.")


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
        return _i.punctuate(text, cleaned + ".")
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
        return _i.t("_repo_list", "a repository")
    if len(names) == 1:
        return _short_repo_name(names[0], room)
    joined = _i.listed(names)
    if len(joined) <= room:
        return joined
    short = _i.t("_repo_list.2", "{value} and {value2} more", value=names[0], value2=len(names) - 1)
    if len(short) <= room:
        return short
    prefix_room = room - len(_i.t("_repo_list.3", " and {value} more", value=len(names) - 1))
    if prefix_room >= 4:
        return _i.t("_repo_list.4", "{_short_repo_name} and {value} more", _short_repo_name=_short_repo_name(names[0], prefix_room), value=len(names) - 1)
    return count(len(names), "repository", "repositories")


# Shown when no repository in a multi-repository session has changes.
# words: draft
MULTI_CHANGES_EMPTY: Note = _i.Word("MULTI_CHANGES_EMPTY", "No changes")

# Shown beside a repository that has no remote configured.
# words: draft
NO_REMOTE_LOCAL_ONLY: Note = _i.Word("NO_REMOTE_LOCAL_ONLY", "No remote, local only")

# Shown beside a partial multi-repository merge.
# words: draft
MULTI_PARTIAL_NOTE: Sentence = _i.Word("MULTI_PARTIAL_NOTE", "Review each repository before retrying.")

# Shown when a merge stopped after a crash before any branch moved.
# words: draft
MULTI_INTERRUPTED_CLEAN: Sentence = _i.Word("MULTI_INTERRUPTED_CLEAN", "Merge interrupted before any branch changed. Ready to retry.")

# Short session-list line for a clean interrupted multi-repository merge.
# words: draft
MULTI_INTERRUPTED_LINE: Line = _i.Word("MULTI_INTERRUPTED_LINE", "Merge interrupted before any branch changed, ready to retry")

# Shown in the confirm sheet before merging several repositories.
# words: draft
MULTI_MERGE_NOTE: Sentence = _i.Word("MULTI_MERGE_NOTE", "Merges all or none, verifying every added line.")

# Multi-repository buttons.
# words: draft
COMMIT_ALL: Button = _i.Word("COMMIT_ALL", "Commit all")
# words: draft
PUSH_ALL: Button = _i.Word("PUSH_ALL", "Push all")
# words: draft
OPEN_PULL_REQUESTS: Button = _i.Word("OPEN_PULL_REQUESTS", "Open pull requests")
# words: draft
UNDO_MERGE: Button = _i.Word("UNDO_MERGE", "Undo merge")
# words: draft
REVERT_MERGED: Button = _i.Word("REVERT_MERGED", "Revert merged")
# words: draft
RETRY_REMAINING: Button = _i.Word("RETRY_REMAINING", "Retry remaining")


# Retries a failed push for one repository.
# words: draft
def retry_repo(repo_name: str) -> Button:
    cleaned = repo_name.strip()
    if cleaned and len(cleaned.split()) == 1 and len(cleaned) <= 18:
        return _i.t("retry_repo", "Retry {cleaned}", cleaned=cleaned)
    return __getattr__("TRY_AGAIN")


# Confirm button for merging `repo_count` repositories together.
# words: draft
def multi_merge_button(repo_count: int) -> Button:
    return _i.t("multi_merge_button", "Merge {repo_count}", repo_count=repo_count)


# Confirm sheet heading for merging several repositories.
# words: draft
def multi_merge_title(repo_count: int, branch: str | None) -> Question:
    target = _i.t("multi_merge_title", " into {branch}", branch=branch) if branch else ""
    label = count(repo_count, "repository", "repositories")
    text = _i.t("multi_merge_title.2", "Merge {label}{target}?", label=label, target=target)
    if len(text) <= 160:
        return text
    return _i.t("multi_merge_title.3", "Merge {label}?", label=label)


# Summary at the top of Changes for a multi-repository session.
# words: draft
def multi_changes_summary(changed_count: int, unchanged_count: int) -> Note:
    if changed_count <= 0:
        return __getattr__("MULTI_CHANGES_EMPTY")
    changed_part = _i.t("multi_changes_summary", "{count} changed", count=count(changed_count, 'repository', 'repositories'))
    if unchanged_count <= 0:
        return _fit_short(changed_part)
    return _fit_short(_i.t("multi_changes_summary.2", "{changed_part}, {unchanged_count} unchanged", changed_part=changed_part, unchanged_count=unchanged_count))


# Line when repositories changed and checks are not known yet.
# words: draft
def multi_changed_repos(repo_count: int) -> Line:
    return _fit_short(_i.t("multi_changed_repos", "{count} changed", count=count(repo_count, 'repository', 'repositories')))


# Line when changed repositories have no checks chosen.
# words: draft
def multi_without_checks(repo_count: int) -> Line:
    return _fit_short(_i.t("multi_without_checks", "{count} changed, no checks chosen", count=count(repo_count, 'repository', 'repositories')))


# Line when chosen checks have not run for the current files.
# words: draft
def multi_not_checked(repo_count: int) -> Line:
    return _fit_short(_i.t("multi_not_checked", "{count} changed, checks not run", count=count(repo_count, 'repository', 'repositories')))


# Line when a person stopped checks for a multi-repository session.
# words: draft
def multi_checks_stopped(repo_count: int) -> Line:
    return _fit_short(_i.t("multi_checks_stopped", "{count} changed, checks stopped", count=count(repo_count, 'repository', 'repositories')))


# Line when all chosen checks passed across changed repositories.
# words: draft
def multi_checks_passed(passed_count: int, repo_count: int) -> Line:
    base = checks_passed(passed_count)
    if repo_count <= 1:
        return _fit_short(base)
    return _fit_short(_i.t("multi_checks_passed", "{base} across {count}", base=base, count=count(repo_count, 'repository', 'repositories')))


# Active line while checks run in one repository.
# words: draft
def multi_running_checks(repo_name: str) -> Line:
    prefix = _i.t("multi_running_checks", "Running checks in ")
    return _i.t("multi_running_checks.2", "{prefix}{_short_repo_name}", prefix=prefix, _short_repo_name=_short_repo_name(repo_name, 60 - len(prefix)))


# Line when one or more repositories clash before any branch moved.
# words: draft
def multi_clash(clash_names: list[str], waiting_names: list[str]) -> Line:
    if not waiting_names:
        prefix = _i.t("multi_clash", "Clash in ")
        return _i.t("multi_clash.2", "{prefix}{_repo_list}", prefix=prefix, _repo_list=_repo_list(clash_names, 60 - len(prefix)))
    fallback_who = (
        4 if len(clash_names) <= 1 else len(count(len(clash_names), "repository", "repositories"))
    )
    if len(waiting_names) == 1:
        wait_room = min(18, max(6, 60 - len(_i.t("multi_clash", "Clash in ")) - fallback_who - len(_i.t("multi_clash.3", ",  wasn’t merged"))))
        wait_part = _i.t("multi_clash.4", ", {_short_repo_name} wasn’t merged", _short_repo_name=_short_repo_name(waiting_names[0], wait_room))
    else:
        joined = _i.listed(waiting_names)
        max_wait = 60 - len(_i.t("multi_clash", "Clash in ")) - fallback_who - len(_i.t("multi_clash.5", ",  weren’t merged"))
        if len(joined) <= max_wait:
            wait_part = _i.t("multi_clash.6", ", {joined} weren’t merged", joined=joined)
        else:
            wait_part = _i.t("multi_clash.7", ", {len} others weren’t merged", len=len(waiting_names))
    room = 60 - len(_i.t("multi_clash", "Clash in ")) - len(wait_part)
    who = _repo_list(clash_names, max(room, 4))
    return _fit_short(_i.t("multi_clash.8", "Clash in {who}{wait_part}", who=who, wait_part=wait_part))


# Note beside Resolve clash in a multi-repository session.
# words: draft
def multi_clash_note(clash_names: list[str], repo_count: int = 2) -> Note:
    if len(clash_names) == 1:
        if repo_count == 2:
            prefix = _i.t("multi_clash_note", "Both repositories are waiting until ")
        elif repo_count > 2:
            prefix = _i.t("multi_clash_note.2", "All {repo_count} repositories are waiting until ", repo_count=repo_count) if repo_count < 100 else _i.t("multi_clash_note.3", "All repositories are waiting until ")
        else:
            prefix = _i.t("multi_clash_note.4", "Waiting until ")
        suffix = _i.t("multi_clash_note.5", " is resolved")
        who = _short_repo_name(clash_names[0], max(60 - len(prefix) - len(suffix), 4))
        return _fit_short(_i.t("multi_clash_note.6", "{prefix}{who}{suffix}", prefix=prefix, who=who, suffix=suffix))
    prefix = _i.t("multi_clash_note.7", "Waiting until ")
    suffix = _i.t("multi_clash_note.8", " are resolved")
    who = _repo_list(clash_names, max(60 - len(prefix) - len(suffix), 4))
    return _fit_short(_i.t("multi_clash_note.9", "{prefix}{who}{suffix}", prefix=prefix, who=who, suffix=suffix))


# Line when checks failed in one or more repositories before merging.
# words: draft
def multi_checks_failed(failed_names: list[str]) -> Line:
    prefix = _i.t("multi_checks_failed", "Checks failed in ")
    suffix = _i.t("multi_checks_failed.2", ", nothing merged")
    who = _repo_list(failed_names, 60 - len(prefix) - len(suffix))
    return _fit_short(_i.t("multi_checks_failed.3", "{prefix}{who}{suffix}", prefix=prefix, who=who, suffix=suffix))


# Line after a mid-merge failure rolled back every earlier repository.
# words: draft
def multi_rolled_back(
    branch: str | None, failed_names: list[str], reverted_names: list[str]
) -> Line:
    prefix = _i.t("multi_rolled_back", "Not merged into {_short_repo_name}, ", _short_repo_name=_short_repo_name(branch, 16)) if branch else _i.t("multi_rolled_back.2", "Not merged, ")
    if not reverted_names:
        who = _repo_list(failed_names, max(60 - len(prefix) - len(_i.t("multi_rolled_back.3", " failed")), 4))
        return _fit_short(_i.t("multi_rolled_back.4", "{prefix}{who} failed", prefix=prefix, who=who))
    room = 60 - len(prefix) - len(_i.t("multi_rolled_back.5", " failed,  reverted"))
    if len(failed_names) == 1 and len(reverted_names) == 1:
        half = max(room // 2, 4)
        failed_label = _short_repo_name(failed_names[0], half)
        reverted_label = _short_repo_name(reverted_names[0], max(room - len(failed_label), 4))
        return _fit_short(_i.t("multi_rolled_back.6", "{prefix}{failed_label} failed, {reverted_label} reverted", prefix=prefix, failed_label=failed_label, reverted_label=reverted_label))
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
    return _fit_short(_i.t("multi_rolled_back.7", "{prefix}{failed_label} failed, {reverted_label} reverted", prefix=prefix, failed_label=failed_label, reverted_label=reverted_label))


# Line when some repositories merged and others did not.
# words: draft
def multi_partial(merged_names: list[str], unmerged_names: list[str]) -> Line:
    if not unmerged_names:
        return _fit_short(_i.t("multi_partial", "{_repo_list} merged", _repo_list=_repo_list(merged_names, 53)))
    if not merged_names:
        return _fit_short(_i.t("multi_partial.2", "{_repo_list} didn’t merge", _repo_list=_repo_list(unmerged_names, 46)))
    room = 60 - len(_i.t("multi_partial.3", " merged,  didn’t"))
    merged_room = max(room // 2, 6)
    merged_label = _repo_list(merged_names, merged_room)
    unmerged_label = _repo_list(unmerged_names, max(room - len(merged_label), 6))
    return _fit_short(_i.t("multi_partial.4", "{merged_label} merged, {unmerged_label} didn’t", merged_label=merged_label, unmerged_label=unmerged_label))


# Note when rollback skipped a repository whose target branch moved.
# words: draft
def multi_unsafe_note(unsafe_names: list[str], branch: str | None) -> Sentence:
    target = branch or _i.t("multi_unsafe_note", "the target branch")
    who = _repo_list(unsafe_names, 48)
    return _fit_sentence(
        _i.t("multi_unsafe_note.2", "Couldn’t revert {who} because {target} moved. Nothing was overwritten.", who=who, target=target)
    )


# Line when a push was refused after another repository went through.
# words: draft
def multi_push_refused(pushed_names: list[str], refused_names: list[str]) -> Line:
    if not pushed_names:
        suffix = _i.tn("multi_push_refused", len(refused_names), {"one": " push refused", "other": " pushes refused"})
        return _fit_short(_i.t("multi_push_refused.2", "{_repo_list}{suffix}", _repo_list=_repo_list(refused_names, 60 - len(suffix)), suffix=suffix))
    if len(refused_names) == 1:
        suffix = _i.t("multi_push_refused.3", " push refused")
        room = 60 - len(_i.t("multi_push_refused.4", "Pushed , ")) - len(suffix)
        pushed_label = _repo_list(pushed_names, max(room // 2, 6))
        refused_label = _short_repo_name(refused_names[0], max(room - len(pushed_label), 6))
        return _fit_short(_i.t("multi_push_refused.5", "Pushed {pushed_label}, {refused_label}{suffix}", pushed_label=pushed_label, refused_label=refused_label, suffix=suffix))
    tail = _i.t("multi_push_refused.6", ", {len} pushes refused", len=len(refused_names))
    pushed_label = _repo_list(pushed_names, max(60 - len(_i.t("multi_push_refused.7", "Pushed ")) - len(tail), 6))
    return _fit_short(_i.t("multi_push_refused.8", "Pushed {pushed_label}{tail}", pushed_label=pushed_label, tail=tail))


# Note after a partial push refusal confirming what stayed pushed.
# words: draft
def multi_push_refused_note(pushed_names: list[str]) -> Sentence:
    if len(pushed_names) == 1:
        return _fit_sentence(_i.t("multi_push_refused_note", "The remote for {_short_repo_name} wasn’t reverted.", _short_repo_name=_short_repo_name(pushed_names[0], 60)))
    return _fit_sentence(_i.t("multi_push_refused_note.2", "Remotes for {_repo_list} weren’t reverted.", _repo_list=_repo_list(pushed_names, 60)))


# Line after a restart found a push partly finished.
# words: draft
def multi_push_interrupted(pushed_names: list[str], remaining_names: list[str]) -> Line:
    prefix = _i.t("multi_push_interrupted", "Push interrupted, ")
    if not pushed_names:
        if not remaining_names:
            return _fit_short(_i.t("multi_push_interrupted.2", "Push interrupted"))
        who = _repo_list(remaining_names, max(60 - len(prefix) - len(_i.t("multi_push_interrupted.3", " not pushed")), 4))
        return _fit_short(_i.t("multi_push_interrupted.4", "{prefix}{who} not pushed", prefix=prefix, who=who))
    if not remaining_names:
        who = _repo_list(pushed_names, max(60 - len(prefix) - len(_i.t("multi_push_interrupted.5", " pushed")), 4))
        return _fit_short(_i.t("multi_push_interrupted.6", "{prefix}{who} pushed", prefix=prefix, who=who))
    room = 60 - len(prefix) - len(_i.t("multi_push_interrupted.7", " pushed,  didn’t"))
    if len(pushed_names) == 1 and len(remaining_names) == 1:
        pushed_label = _short_repo_name(pushed_names[0], max(room // 2, 4))
        remaining_label = _short_repo_name(remaining_names[0], max(room - len(pushed_label), 4))
        return _fit_short(_i.t("multi_push_interrupted.8", "{prefix}{pushed_label} pushed, {remaining_label} didn’t", prefix=prefix, pushed_label=pushed_label, remaining_label=remaining_label))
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
    return _fit_short(_i.t("multi_push_interrupted.9", "{prefix}{pushed_label} pushed, {remaining_label} didn’t", prefix=prefix, pushed_label=pushed_label, remaining_label=remaining_label))


# Line after a restart found a merge partly applied.
# words: draft
def multi_interrupted_partial(merged_names: list[str], unmerged_names: list[str]) -> Line:
    prefix = _i.t("multi_interrupted_partial", "Merge interrupted, ")
    if not unmerged_names:
        return _fit_short(_i.t("multi_interrupted_partial.3", "{prefix}{_repo_list} merged", prefix=prefix, _repo_list=_repo_list(merged_names, max(60 - len(prefix) - len(_i.t("multi_interrupted_partial.2", ' merged')), 4))))
    if not merged_names:
        return _fit_short(
            _i.t("multi_interrupted_partial.5", "{prefix}{_repo_list} didn’t merge", prefix=prefix, _repo_list=_repo_list(unmerged_names, max(60 - len(prefix) - len(_i.t("multi_interrupted_partial.4", ' didn’t merge')), 4)))
        )
    if len(merged_names) == 1 and len(unmerged_names) == 1:
        room = 60 - len(prefix) - len(_i.t("multi_interrupted_partial.6", " merged,  didn’t"))
        merged_label = _short_repo_name(merged_names[0], max(room // 2, 4))
        unmerged_label = _short_repo_name(unmerged_names[0], max(room - len(merged_label), 4))
        return _fit_short(_i.t("multi_interrupted_partial.7", "{prefix}{merged_label} merged, {unmerged_label} didn’t", prefix=prefix, merged_label=merged_label, unmerged_label=unmerged_label))
    merged_label = (
        _short_repo_name(merged_names[0], 8) if len(merged_names) == 1 else str(len(merged_names))
    )
    unmerged_label = (
        _short_repo_name(unmerged_names[0], 8)
        if len(unmerged_names) == 1
        else str(len(unmerged_names))
    )
    return _fit_short(_i.t("multi_interrupted_partial.8", "{prefix}{merged_label} merged, {unmerged_label} didn’t", prefix=prefix, merged_label=merged_label, unmerged_label=unmerged_label))


# Aggregate proof line when all participating repositories arrived in main.
# words: draft
def multi_all_in_main(lines: int, branch: str | None, repo_count: int) -> Line:
    if repo_count <= 1:
        return _fit_short(all_in_main(lines, branch))
    repos = count(repo_count, "repository", "repositories")
    return _fit_short(_i.t("multi_all_in_main", "{all_in_main} across {repos}", all_in_main=all_in_main(lines, branch), repos=repos))


# Aggregate proof line when lines arrived and some changed later.
# words: draft
def multi_in_main_changed(
    lines: int, changed_count: int, branch: str | None, repo_count: int
) -> Line:
    if repo_count <= 1:
        return _fit_short(in_main_and_changed(lines, changed_count, branch))
    repos = count(repo_count, "repository", "repositories")
    if changed_count >= lines:
        where = _i.t("multi_in_main_changed", " in {branch}", branch=branch) if branch else ""
        return _fit_short(_i.t("multi_in_main_changed.2", "All changed later{where}, {repos}", where=where, repos=repos))
    where = _i.t("multi_in_main_changed", " in {branch}", branch=branch) if branch else _i.t("multi_in_main_changed.3", " merged")
    return _fit_short(_i.t("multi_in_main_changed.4", "{value} of {lines}{where}, {changed_count} changed, {repos}", value=_i.number(lines - changed_count, ","), lines=_i.number(lines, ","), where=where, changed_count=_i.number(changed_count, ","), repos=repos))


# Aggregate proof line when the weakest repository could not be fully verified.
# words: draft
def multi_unclear(repo_name: str) -> Line:
    prefix = _i.t("multi_unclear", "Merged, couldn’t verify all lines in ")
    return _i.t("multi_unclear.2", "{prefix}{_short_repo_name}", prefix=prefix, _short_repo_name=_short_repo_name(repo_name, 60 - len(prefix)))


# Aggregate proof line when lines are missing in one repository.
# words: draft
def multi_lines_lost(lines: int, branch: str | None, repo_name: str) -> Line:
    short_branch = _short_repo_name(branch, 20) if branch else None
    prefix = _i.t("multi_lines_lost", "{lines_lost} in ", lines_lost=lines_lost(lines, short_branch))
    return _fit_short(_i.t("multi_lines_lost.2", "{prefix}{_short_repo_name}", prefix=prefix, _short_repo_name=_short_repo_name(repo_name, max(60 - len(prefix), 4))))


# Aggregate line when a repository failed landing for another reason.
# words: draft
def multi_not_landed(branch: str | None, repo_name: str, reason: str) -> Line:
    prefix = _i.t("multi_not_landed", "Not merged into {_short_repo_name}, ", _short_repo_name=_short_repo_name(branch, 16)) if branch else _i.t("multi_not_landed.2", "Not merged, ")
    clean_reason = reason.strip().rstrip(".")
    if not clean_reason:
        return _fit_short(_i.t("multi_not_landed.4", "{prefix}{_short_repo_name} failed", prefix=prefix, _short_repo_name=_short_repo_name(repo_name, 60 - len(prefix) - len(_i.t("multi_not_landed.3", ' failed')))))
    room = 60 - len(prefix) - 2
    who = _short_repo_name(repo_name, max(min(len(repo_name), room // 2), 4))
    left = max(room - len(who), 6)
    return _fit_short(_i.t("multi_not_landed.5", "{prefix}{who}: {value}", prefix=prefix, who=who, value=clean_reason[:left]))


# Error after committing one repository when a later repository stopped.
# words: draft
def multi_commit_partial(committed_names: list[str], failed_name: str, detail: str) -> Sentence:
    committed = _repo_list(committed_names, 40)
    prefix = _i.t("multi_commit_partial", "Committed {committed}. Stopped at {failed_name}", committed=committed, failed_name=failed_name)
    cleaned = clean_said(detail).rstrip(".…")
    if not cleaned:
        return _fit_sentence(prefix)
    room = 160 - len(prefix) - 3
    if room < 10:
        return _fit_sentence(prefix)
    return _fit_sentence(_i.t("multi_commit_partial.2", "{prefix}: {_trim_sentence_words}", prefix=prefix, _trim_sentence_words=_trim_sentence_words(cleaned, room)))


# Error after opening one pull request when a sibling failed.
# words: draft
def multi_pr_partial(opened_label: str, failed_name: str, detail: str) -> Sentence:
    prefix = _i.t("multi_pr_partial", "Opened {opened_label}. Stopped at {failed_name}", opened_label=opened_label, failed_name=failed_name)
    cleaned = clean_said(detail).rstrip(".…")
    if not cleaned:
        return _fit_sentence(prefix)
    room = 160 - len(prefix) - 3
    if room < 10:
        return _fit_sentence(prefix)
    return _fit_sentence(_i.t("multi_pr_partial.2", "{prefix}: {_trim_sentence_words}", prefix=prefix, _trim_sentence_words=_trim_sentence_words(cleaned, room)))


# Explains why Undo merge is blocked after a push.
# words: draft
def multi_undo_push_blocked(repo_name: str, remote_name: str) -> Sentence:
    return _fit_sentence(
        _i.t("multi_undo_push_blocked", "Can’t undo after pushing {_short_repo_name} to {_short_repo_name2}.", _short_repo_name=_short_repo_name(repo_name, 40), _short_repo_name2=_short_repo_name(remote_name, 40))
    )


# words: draft
def multi_undo_incomplete(names: list[str]) -> Sentence:
    return _fit_sentence(_i.t(
        "multi_undo_incomplete", "Undo stopped. Still merged in {names}. Review each repository.", names=_repo_list(names, 80)
    ))


# Explains why Undo merge refused because a target branch moved.
# words: draft
def multi_undo_moved_blocked(repo_name: str, branch: str | None) -> Sentence:
    target = branch or _i.t("multi_undo_moved_blocked", "the target branch")
    return _fit_sentence(
        _i.t("multi_undo_moved_blocked.2", "Couldn’t undo merge because {target} moved in {_short_repo_name}. Nothing was changed.", target=target, _short_repo_name=_short_repo_name(repo_name, 40))
    )


# Plain non-Git folder summary row with zero Git terms.
# words: draft
def multi_plain_row(repo_name: str, files: int) -> Part:
    return _i.t("multi_plain_row", "{repo_name}, {count} changed", repo_name=repo_name, count=count(files, 'file'))


# Read-only repository summary row.
# words: draft
def multi_readonly_row(repo_name: str) -> Part:
    return _i.t("multi_readonly_row", "{repo_name}, read only, excluded from merges", repo_name=repo_name)


# Overflow row for collapsed clean repositories.
# words: draft
def multi_overflow_row(unchanged_count: int) -> Part:
    return _i.t("multi_overflow_row", "{unchanged_count} unchanged, show all", unchanged_count=_i.number(unchanged_count, ","))

# ------------------------------------------------------------- speaking

# words: draft
DECISION_REVIEW: Button = _i.Word("DECISION_REVIEW", "Review")

# words: draft
DECISION_MUST_READ_AT_STAKE: Sentence = _i.Word("DECISION_MUST_READ_AT_STAKE", "High-risk action. Open to review before allowing.")

# words: draft
DECISION_MUST_READ_DIFF: Sentence = _i.Word("DECISION_MUST_READ_DIFF", "Open to review file changes before allowing.")

# words: draft
DECISION_MUST_READ_SECRET: Sentence = _i.Word("DECISION_MUST_READ_SECRET", "Enter secret values in the private .env prompt.")

# words: draft
DECISION_MUST_READ_LOST: Sentence = _i.Word("DECISION_MUST_READ_LOST", "Review lines missing from main before deciding.")

# words: draft
DECISION_MUST_READ_QUESTION_MISSING: Sentence = _i.Word("DECISION_MUST_READ_QUESTION_MISSING", "Open this session to view the updated question.")

# words: draft
DECISION_SANDBOX_NOTE: Sentence = _i.Word("DECISION_SANDBOX_NOTE", "Can only write inside this folder and build caches.")

# words: draft
DECISION_UNSANDBOXED_NOTE: Sentence = _i.Word("DECISION_UNSANDBOXED_NOTE", "Can write anywhere on your computer.")


# ------------------------------------------------------------- glance

# Updating an agent widget slot faster than the 15-second limit.
# words: draft
WIDGET_TOO_FAST: Sentence = _i.Word("WIDGET_TOO_FAST", "Wait 15 seconds before updating this widget.")

# Trying to create a 7th agent widget slot.
# words: draft
WIDGET_TOO_FULL: Sentence = _i.Word("WIDGET_TOO_FULL", "Limit of 6 agent widgets reached. Remove one first.")

# Agent widget payload does not match metric, progress, list, or status.
# words: draft
WIDGET_BAD_FORM: Sentence = _i.Word("WIDGET_BAD_FORM", "Widget data doesn’t match one of the 4 allowed forms.")

# Author name uses a reserved label or invalid value.
# words: draft
WIDGET_BAD_BY: Sentence = _i.Word("WIDGET_BAD_BY", "Choose a different author name for this widget.")

# ------------------------------------------------------------- moving in

# Tried to continue an imported conversation that is not in the index.
# words: draft
IMPORT_NOT_FOUND: Sentence = _i.Word("IMPORT_NOT_FOUND", "This conversation wasn’t found in the import list.")

# Tried to continue an imported conversation whose source file was removed.
# words: draft
IMPORT_FILE_MISSING: Sentence = _i.Word("IMPORT_FILE_MISSING", "The original file was removed. You can start with the saved summary.")

# Tried to start a scan or clear the index while another scan is still running.
# words: draft
IMPORT_SCAN_RUNNING: Sentence = _i.Word("IMPORT_SCAN_RUNNING", "A scan is already running. Wait for it to finish.")


# ------------------------------------------------------------- keybindings

# Couldn't read or parse keybindings.json on disk; defaults remain active.
# words: draft
KEYBINDINGS_LOAD_FAILED: Sentence = _i.Word("KEYBINDINGS_LOAD_FAILED", "Couldn’t load keybindings.json. Previous shortcuts still work.")

# Keybindings schema version or structure is invalid.
# words: draft
KEYBINDINGS_BAD_SCHEMA: Sentence = _i.Word("KEYBINDINGS_BAD_SCHEMA", "Couldn’t read these shortcuts. Check the file format and try again.")


# A keybinding names a command not in default-keybindings.json.
# words: draft
def key_unknown_command(command: str) -> Sentence:
    return _i.t("key_unknown_command", "Unknown command: {command}.", command=command)


# A command appears more than once in keybindings.json.
# words: draft
def key_duplicate_command(command: str) -> Sentence:
    return _i.t("key_duplicate_command", "Shortcut for {command} is listed more than once.", command=command)


# A keybinding uses an unsupported or empty key name.
# words: draft
def key_invalid(key: str) -> Sentence:
    return _i.t("key_invalid", "Unrecognized key: {key}.", key=key) if key else _i.t("key_invalid.2", "Choose a key for this shortcut.")


# A keybinding uses an unsupported modifier name.
# words: draft
def key_invalid_modifier(modifier: str) -> Sentence:
    return _i.t("key_invalid_modifier", "Unrecognized modifier: {modifier}.", modifier=modifier)


# A keybinding uses an unsupported context name.
# words: draft
def key_invalid_context(context: str) -> Sentence:
    return _i.t("key_invalid_context", "Unrecognized scope: {context}.", context=context)


# A keybinding uses a shortcut reserved by macOS.
# words: draft
def key_reserved(keys: str) -> Sentence:
    return _i.t("key_reserved", "{keys} belongs to macOS and can’t be changed.", keys=keys)


# A keybinding tries to use Escape, which closes panels and recorders.
# words: draft
def key_escape(keys: str) -> Sentence:
    return _i.t("key_escape", "{keys} is reserved for closing panels and can’t be changed.", keys=keys)


# A keybinding uses a fixed menu shortcut from Hypergravity.
# words: draft
def key_fixed_menu(keys: str) -> Sentence:
    return _i.t("key_fixed_menu", "{keys} is used by Hypergravity menus and can’t be changed.", keys=keys)


# A keybinding uses a text editing shortcut in a view where typing needs it.
# words: draft
def key_editing(keys: str) -> Sentence:
    return _i.t("key_editing", "{keys} is used for editing text in this view.", keys=keys)


# A printing key or shift-only key needs Command, Option, or Control.
# words: draft
KEY_MODIFIER_REQUIRED: Sentence = _i.Word("KEY_MODIFIER_REQUIRED", "Add Command, Option, or Control so this doesn’t block typing.")


# A bare Return, Delete, or arrow key was assigned in an unsupported context.
# words: draft
def key_context_restricted(keys: str, allowed: str) -> Sentence:
    return _i.t("key_context_restricted", "{keys} can only be used without modifiers {allowed}.", keys=keys, allowed=allowed)


# Two commands share the same shortcut in overlapping contexts.
# words: draft
def key_clash(command: str, context: str) -> Sentence:
    return _i.t("key_clash", "Already used by {command} ({context}).", command=command, context=context)


# ------------------------------------------------------------- phone import

# Only a paired iPhone may import phone-only sessions.
# words: draft
PHONE_IMPORT_ONLY: Sentence = _i.Word("PHONE_IMPORT_ONLY", "Only a paired iPhone can copy sessions to your computer.")

# Tried to send a message to an imported iPhone session before switching agents.
# words: draft
PHONE_SESSION_READ_ONLY: Sentence = _i.Word("PHONE_SESSION_READ_ONLY", "Copied from your iPhone. Choose an agent to continue here.")


# ------------------------------------------------------------- rules

# Creating or rotating a web message secret when Keychain cannot provide the encryption key.
# words: draft
RULE_KEY_UNAVAILABLE: Sentence = _i.Word("RULE_KEY_UNAVAILABLE", "Couldn’t access your computer’s Keychain to save the web message secret.")

# Saving a rule file or instruction file whose contents moved since it was reviewed.
# words: draft
RULE_TARGET_CHANGED: Sentence = _i.Word("RULE_TARGET_CHANGED", "This file changed elsewhere. Review it before saving.")


# ------------------------------------------------------------- terminal

# A session already has 12 running PTY terminals.
# words: draft
TOO_MANY_TERMINALS: Sentence = _i.Word("TOO_MANY_TERMINALS", "At most 12 terminals can run in one session. Close one first.")

# Shown when a rule run finishes with no findings, changes, or holds.
# words: draft
RULE_QUIET_NONE: Line = _i.Word("RULE_QUIET_NONE", "Nothing to do")

# Shown when a rule stops automatically after hitting its consecutive failure limit.
# words: draft
RULE_FAILED_THREE: Sentence = _i.Word("RULE_FAILED_THREE", "Failed 3 times, stopped.")

# Shown when a rule TOML file on disk no longer matches the approved hash.
# words: draft
RULE_FILE_CHANGED: Sentence = _i.Word("RULE_FILE_CHANGED", "Rule file changed. Review it before turning the rule back on.")

# Shown when rules pause globally due to low disk space or ENOSPC.
# words: draft
RULE_DISK_LOW: Sentence = _i.Word("RULE_DISK_LOW", "Paused until more disk space is free.")

# Shown when an external_once step was interrupted and cannot be retried safely.
# words: draft
RULE_UNCERTAIN: Sentence = _i.Word("RULE_UNCERTAIN", "Check whether this finished before running it again.")
RULE_REVIEW_STEP: Line = _i.Word("RULE_REVIEW_STEP", "Review the held step in Rules")  # words: draft

# Shown when a local_copy step cannot restore from a checkpoint after restart.
# words: draft
RULE_RESTART_MID_STEP: Sentence = _i.Word("RULE_RESTART_MID_STEP", "Stopped mid-step after restart.")

# Shown when a rule uses an external CLI whose token usage arrives per turn.
# words: draft
RULE_EXTERNAL_BUDGET: Sentence = _i.Word("RULE_EXTERNAL_BUDGET", "This agent reports usage after each turn, not mid-turn.")

# Shown when a rule tries to edit files or run commands in a folder without Git.
# words: draft
RULE_NON_GIT_ASK_ONLY: Sentence = _i.Word("RULE_NON_GIT_ASK_ONLY", "Projects without Git only allow read-only Ask rules.")

# Shown when the global rules kill switch is enabled.
# words: draft
RULE_PAUSED_ALL: Sentence = _i.Word("RULE_PAUSED_ALL", "All rules are stopped.")

# Shown when a rule hits its daily run cap.
# words: draft
RULE_DAILY_BUDGET: Sentence = _i.Word("RULE_DAILY_BUDGET", "Reached today’s run limit for this rule.")

# Shown when a rule run exceeds its max_minutes wall-clock budget.
# words: draft
RULE_TIME_BUDGET: Sentence = _i.Word("RULE_TIME_BUDGET", "Stopped at the time limit for this rule.")

# Shown when a rule run exceeds its max_tokens budget.
# words: draft
RULE_TOKEN_BUDGET: Sentence = _i.Word("RULE_TOKEN_BUDGET", "Stopped at the usage limit for this rule.")

# Shown when a second run is requested while the same rule is already running.
# words: draft
RULE_RUNNING: Sentence = _i.Word("RULE_RUNNING", "This rule is already running.")
RULE_REVIEW_BEFORE_DELETE: Sentence = _i.Word("RULE_REVIEW_BEFORE_DELETE", "Check whether the step finished before deleting this rule.")  # words: draft
RULE_REMOVED: Sentence = _i.Word("RULE_REMOVED", "The rule was deleted.")  # words: draft

# Shown when approving or denying a step whose state or payload hash changed.
# words: draft
RULE_DECISION_CONFLICT: Sentence = _i.Word("RULE_DECISION_CONFLICT", "This step or its preview changed. Review it again.")

# Shown when macOS Seatbelt cannot sandbox a rule command.
# words: draft
RULE_SANDBOX_UNAVAILABLE: Sentence = _i.Word("RULE_SANDBOX_UNAVAILABLE", "Command didn’t run because this computer can’t restrict rule commands.")


# Shown when a rule stops after a configured consecutive failure count.
# words: draft
def rule_failed_stop(failures: int) -> Sentence:
    if failures == 3:
        return __getattr__("RULE_FAILED_THREE")
    return _i.t("rule_failed_stop", "Failed {count}, stopped.", count=count(failures, 'time'))


# Shown when a rule edits its own definition or project instructions.
# words: draft
def rule_protected_change(path: str) -> Line:
    name = Path(path).name or path
    return _i.t("rule_protected_change", "Change protected file {name}", name=name)


# words: draft
UPDATE_STARTING: Sentence = _i.Word("UPDATE_STARTING", "Hypergravity is checking the update. Try again in a moment.")

# words: draft
UPDATE_PRIVATE: Sentence = _i.Word("UPDATE_PRIVATE", "This folder contains Hypergravity or its updates.")

# Shown when a child agent tries to create, change, enable, delete, or start a rule.
# words: draft
RULE_AGENT_REFUSED: Sentence = _i.Word("RULE_AGENT_REFUSED", "Agents can suggest rules, not create, change, or start them.")

# Note inside the rule deletion confirm dialog.
# words: draft
RULE_DELETE_NOTE: Sentence = _i.Word("RULE_DELETE_NOTE", "Keeps the rule file unless you choose to remove it.")

# Shown when a requested rule ID does not exist.
# words: draft
RULE_NOT_FOUND: Sentence = _i.Word("RULE_NOT_FOUND", "That rule wasn’t found.")

# Shown when a requested suggestion ID does not exist.
# words: draft
RULE_SUGGESTION_NOT_FOUND: Sentence = _i.Word("RULE_SUGGESTION_NOT_FOUND", "That suggestion wasn’t found.")

# Shown when acting on a suggestion that is no longer pending.
# words: draft
RULE_SUGGESTION_NOT_PENDING: Sentence = _i.Word("RULE_SUGGESTION_NOT_PENDING", "That suggestion was already handled.")

# Shown when a mutating rule request omits explicit confirmation.
# words: draft
RULE_CONFIRM_REQUIRED: Sentence = _i.Word("RULE_CONFIRM_REQUIRED", "Confirm this action before continuing.")

# Shown when a rule or suggestion contains secret-shaped text.
# words: draft
RULE_SECRET_FOUND: Sentence = _i.Word("RULE_SECRET_FOUND", "Remove secret values before saving.")

# Shown when a phone tries to enable or run an unapproved rule.
# words: draft
RULE_APPROVE_ON_MAC: Sentence = _i.Word("RULE_APPROVE_ON_MAC", "Review and turn on this rule on your computer.")

# Shown when a phone tries to create or rotate a web message secret.
# words: draft
RULE_MAC_ONLY_HOOK: Sentence = _i.Word("RULE_MAC_ONLY_HOOK", "Create or rotate web message secrets on your computer.")

# Shown when a web message rule is saved while no relay hook endpoint is connected.
# words: draft
RULE_RELAY_MISSING: Sentence = _i.Word("RULE_RELAY_MISSING", "Update the relay to receive web messages.")

# Shown when rotating a web message secret on a rule with another trigger kind.
# words: draft
RULE_NOT_WEBHOOK: Sentence = _i.Word("RULE_NOT_WEBHOOK", "This rule doesn’t use web messages.")

# Shown when creating a rule whose slug already exists.
# words: draft
RULE_ALREADY_EXISTS: Sentence = _i.Word("RULE_ALREADY_EXISTS", "A rule with that name already exists.")

# Shown when trying to run a rule that is currently turned off.
# words: draft
RULE_TURN_ON_FIRST: Sentence = _i.Word("RULE_TURN_ON_FIRST", "Turn this rule on before running it.")

# Shown when accepting a rule suggestion without valid rule fields.
# words: draft
RULE_ACCEPT_NEEDS_RULE_SPEC: Sentence = _i.Word("RULE_ACCEPT_NEEDS_RULE_SPEC", "Include valid rule fields before adding this rule.")

# Shown in the Rules entry row when all rules are stopped.
# words: draft
RULE_SUMMARY_ALL_STOPPED: Line = _i.Word("RULE_SUMMARY_ALL_STOPPED", "All stopped")

# Shown in the Rules entry row when no rules are turned on or waiting.
# words: draft
RULE_SUMMARY_NONE_ON: Line = _i.Word("RULE_SUMMARY_NONE_ON", "None on")


# Question inside the rule deletion confirm dialog.
# words: draft
def rule_delete_ask(name: str) -> Question:
    return _i.t("rule_delete_ask", "Delete “{name}”?", name=name)


# Summary shown in the Rules entry row for active and waiting counts.
# words: draft
def rule_summary(on_count: int, waiting_count: int, *, paused_all: bool = False) -> Line:
    if paused_all:
        return __getattr__("RULE_SUMMARY_ALL_STOPPED")
    if on_count <= 0 and waiting_count <= 0:
        return __getattr__("RULE_SUMMARY_NONE_ON")
    if waiting_count > 0:
        return _i.t("rule_summary", "{on_count} on, {waiting_count} waiting", on_count=on_count, waiting_count=waiting_count)
    return _i.t("rule_summary.2", "{on_count} on", on_count=on_count)


# ----------------------------------------------------------------- week page

# words: draft
WEEK_IN_MAIN: Part = _i.Word("WEEK_IN_MAIN", "In main")

# words: draft
WEEK_WAITING: Part = _i.Word("WEEK_WAITING", "Waiting")

# words: draft
WEEK_CAUGHT: Part = _i.Word("WEEK_CAUGHT", "Caught by checks")

# words: draft
WEEK_REWORK: Part = _i.Word("WEEK_REWORK", "Rework by agent")

# words: draft
WEEK_SPENT: Part = _i.Word("WEEK_SPENT", "Spent")

# words: draft
WEEK_LOCAL_AGENT: Part = _i.Word("WEEK_LOCAL_AGENT", "This computer")


# words: draft
def week_empty(days: int) -> Sentence:
    return _i.t("week_empty", "No finished work in the last {count}.", count=count(days, 'day'))


# words: draft
def week_in_main(sessions: int, lines: int, branch: str | None) -> Line:
    verb = _i.t("week_in_main", "merged into {branch}", branch=branch) if branch else _i.t("week_in_main.2", "merged")
    base = _i.t("week_in_main.3", "{count} {verb}", count=count(sessions, 'session'), verb=verb)
    if lines > 0:
        return _i.t("week_in_main.4", "{base}, {count} verified", base=base, count=count(lines, 'line'))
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
        opening = _i.t("week_waited_for_you", "Sessions waited {duration} for you, mostly for `{command}`.", duration=duration, command=command)
        if ask_allow and project:
            return _i.t("week_waited_for_you.2", "{opening} Always allow it in {project}?", opening=opening, project=project)
        return opening
    return _i.t("week_waited_for_you.3", "Sessions waited {duration} for you.", duration=duration)


# words: draft
def week_waited_for_agents(duration: str, median: str | None = None) -> Line:
    if median:
        return _i.t("week_waited_for_agents", "You waited {duration} for agents, {median} median", duration=duration, median=median)
    return _i.t("week_waited_for_agents.2", "You waited {duration} for agents", duration=duration)


# words: draft
def week_check_caught(check_name: str, failures: int, sessions: int) -> Line:
    return _i.t("week_check_caught", "{check_name} caught {count} in {count2}", check_name=check_name, count=count(failures, 'failure'), count2=count(sessions, 'session'))


# words: draft
def week_guard_caught(total: int, label: str, *, stopped: bool) -> Line:
    action = _i.t("week_guard_caught", "stopped") if stopped else _i.t("week_guard_caught.2", "flagged")
    return _i.t("week_guard_caught.3", "{total} {label} {action}", total=_i.number(total, ","), label=label, action=action)


# words: draft
def week_rework_agent(name: str, in_main: int, needed_fixes: int, undone: int) -> Line:
    parts = [_i.t("week_rework_agent", "{in_main} in main", in_main=_i.number(in_main, ","))]
    if needed_fixes:
        fix_word = _i.tn("week_rework_agent.2", needed_fixes, {"one": "a fix", "other": "fixes"})
        parts.append(_i.t("week_rework_agent.3", "{needed_fixes} needed {fix_word}", needed_fixes=_i.number(needed_fixes, ","), fix_word=fix_word))
    if undone:
        parts.append(_i.t("week_rework_agent.4", "{undone} undone", undone=_i.number(undone, ",")))
    return _i.t("week_rework_agent.5", "{name}: {value}", name=name, value=_i.listed(parts))


# words: draft
def week_spend_agent(
    name: str,
    read_label: str | None,
    cached_percent: int | None,
    cost_label: str | None,
) -> Line:
    parts: list[str] = []
    if read_label:
        parts.append(_i.t("week_spend_agent", "{read_label} read", read_label=read_label))
    if cached_percent is not None:
        parts.append(_i.t("week_spend_agent.2", "{cached_percent}% cached", cached_percent=cached_percent))
    if cost_label:
        parts.append(cost_label)
    if not parts:
        return _i.t("week_spend_agent.3", "{name}: no usage recorded", name=name)
    return _i.t("week_spend_agent.4", "{name}: {value}", name=name, value=_i.listed(parts))


# words: draft
def week_item_lines(lines: int) -> Note:
    return _i.t("week_item_lines", "{count} verified", count=count(lines, 'line'))


# words: draft
def week_item_in_main(branch: str | None) -> Note:
    return _i.t("week_item_in_main", "Merged into {branch}", branch=branch) if branch else _i.t("week_item_in_main.2", "Merged")


# words: draft
def week_item_waited(duration: str) -> Note:
    return _i.t("week_item_waited", "Waited {duration}", duration=duration)


# words: draft
def week_item_check_failed(check_name: str, failures: int) -> Note:
    return _i.t("week_item_check_failed", "{check_name}: {count}", check_name=check_name, count=count(failures, 'failure'))


# words: draft
def week_item_guard(total: int, label: str, *, stopped: bool) -> Note:
    return week_guard_caught(total, label, stopped=stopped)


# words: draft
def week_item_rework(in_main: bool, needed_fixes: bool, undone: bool) -> Note:
    parts: list[str] = []
    if in_main:
        parts.append(_i.t("week_item_rework", "in main"))
    if needed_fixes:
        parts.append(_i.t("week_item_rework.2", "follow-up fix"))
    if undone:
        parts.append(_i.t("week_item_rework.3", "undone"))
    return _i.listed(parts) or _i.t("week_item_rework.4", "not in main")


# words: draft
def week_item_spend(read_label: str | None, cost_label: str | None) -> Note:
    parts = [part for part in (f"{read_label} read" if read_label else None, cost_label) if part]
    return _i.listed(parts) if parts else _i.t("week_item_spend", "no usage recorded")


# ------------------------------------------------------------- places

# Label for the computer running this helper.
# words: draft
THIS_MAC: Part = _i.Word("THIS_MAC", "This computer")

# A requested place ID does not exist.
# words: draft
PLACE_NOT_FOUND: Sentence = _i.Word("PLACE_NOT_FOUND", "That computer wasn’t found.")

# Tried to remove this Mac from Places.
# words: draft
CANNOT_FORGET_THIS_MAC: Sentence = _i.Word("CANNOT_FORGET_THIS_MAC", "This computer can’t be removed from Places.")

# An action that requires an SSH computer was called on another kind.
# words: draft
NOT_SSH_PLACE: Sentence = _i.Word("NOT_SSH_PLACE", "That action is only for SSH computers.")

# words: draft
WINDOWS_MOVE: Sentence = _i.Word("WINDOWS_MOVE", "Sessions can’t move to Windows yet. You can use that computer’s models here.")
# words: draft
WINDOWS_SSH: Sentence = _i.Word("WINDOWS_SSH", "For Windows, use a pairing link. SSH setup works on macOS and Linux.")

# Tried to install an SSH helper without confirmation.
# words: draft
INSTALL_CONFIRM_REQUIRED: Sentence = _i.Word("INSTALL_CONFIRM_REQUIRED", "Confirm before installing Hypergravity.")

# Tried to install an SSH helper when no verified bundle is available.
# words: draft
INSTALL_BUNDLE_MISSING: Sentence = _i.Word("INSTALL_BUNDLE_MISSING", "No Hypergravity installer is available for that computer yet.")

# Tried to remove an SSH helper without confirmation.
# words: draft
REMOVE_CONFIRM_REQUIRED: Sentence = _i.Word("REMOVE_CONFIRM_REQUIRED", "Confirm before removing Hypergravity.")

# Tried to forward a port outside 1024..65535.
# words: draft
INVALID_TUNNEL_PORT: Sentence = _i.Word("INVALID_TUNNEL_PORT", "Pick a port between 1024 and 65535.")

# Tried to forward the helper's own port.
# words: draft
TUNNEL_HELPER_PORT_BLOCKED: Sentence = _i.Word("TUNNEL_HELPER_PORT_BLOCKED", "Can’t forward Hypergravity’s own port.")

# Too many preview tunnels are already open for one place.
# words: draft
TUNNEL_LIMIT_REACHED: Sentence = _i.Word("TUNNEL_LIMIT_REACHED", "Too many open previews for this computer. Close one and try again.")

# Tried to close a preview tunnel that is not open.
# words: draft
TUNNEL_NOT_FOUND: Sentence = _i.Word("TUNNEL_NOT_FOUND", "That preview tunnel isn’t open.")


# Preview tunnel could not reach the requested remote port.
# words: draft
def tunnel_unreachable(port: int, place_name: str | None = None) -> Sentence:
    if place_name:
        return _i.t("tunnel_unreachable", "Couldn’t reach port {port} on {place_name}. The tunnel was closed.", port=port, place_name=place_name)
    return _i.t("tunnel_unreachable.2", "Couldn’t reach port {port}. The tunnel was closed.", port=port)


# ------------------------------------------------------------- guests

# Keychain key is unavailable when creating a guest link.
# words: draft
GUEST_KEYCHAIN_UNAVAILABLE: Sentence = _i.Word("GUEST_KEYCHAIN_UNAVAILABLE", "Couldn’t access your computer’s Keychain to create a guest link.")

# Relay is turned off when creating a guest link.
# words: draft
GUEST_RELAY_OFF: Sentence = _i.Word("GUEST_RELAY_OFF", "Turn on the relay in Settings to create a guest link.")

# Relay does not support or refused guest proof registration.
# words: draft
GUEST_RELAY_UNAVAILABLE: Sentence = _i.Word("GUEST_RELAY_UNAVAILABLE", "Couldn’t register this guest link on the relay. Try again later.")

# Guest link was not found.
# words: draft
GUEST_LINK_NOT_FOUND: Sentence = _i.Word("GUEST_LINK_NOT_FOUND", "This guest link wasn’t found.")

# Guest suggestion was not found.
# words: draft
GUEST_SUGGESTION_NOT_FOUND: Sentence = _i.Word("GUEST_SUGGESTION_NOT_FOUND", "This suggestion wasn’t found.")

# Guest suggestion was already accepted or dismissed.
# words: draft
GUEST_SUGGESTION_RESOLVED: Sentence = _i.Word("GUEST_SUGGESTION_RESOLVED", "This suggestion was already reviewed.")

# Guest suggestion cannot be accepted while the session is already running.
# words: draft
GUEST_SESSION_BUSY: Sentence = _i.Word("GUEST_SESSION_BUSY", "The agent is still working. Stop it or wait before accepting.")

# Guest submitted an empty suggestion.
# words: draft
GUEST_SUGGESTION_EMPTY: Sentence = _i.Word("GUEST_SUGGESTION_EMPTY", "Enter a suggestion before sending.")

# Guest exceeded the suggestion rate limit.
# words: draft
GUEST_RATE_LIMITED: Sentence = _i.Word("GUEST_RATE_LIMITED", "Too many suggestions. Wait a minute and try again.")

# Pairing keys rotated while a guest link was being created.
# words: draft
GUEST_PAIRING_ROTATED: Sentence = _i.Word("GUEST_PAIRING_ROTATED", "Pairing keys changed while creating this guest link. Try again.")


# ------------------------------------------------------------- speaking

# A message with images, audio, pins, or attachments exceeds the 12 MB frame cap.
# words: draft
MESSAGE_TOO_LARGE: Sentence = (
    _i.Word("MESSAGE_TOO_LARGE", "This message is over the 12 MB limit. Remove an image or shorten the clip.")
)

# A message could not be serialized because of invalid characters or values.
# words: draft
MESSAGE_INVALID: Sentence = (
    _i.Word("MESSAGE_INVALID", "This message couldn’t be sent because it contains invalid data.")
)

# An audio clip exceeds the 4 MB raw byte limit.
# words: draft
AUDIO_CLIP_TOO_LARGE: Sentence = (
    _i.Word("AUDIO_CLIP_TOO_LARGE", "This audio clip is over the 4 MB limit. Shorten it and try again.")
)

# An audio clip exceeds the 5 minute duration limit.
# words: draft
AUDIO_CLIP_TOO_LONG: Sentence = (
    _i.Word("AUDIO_CLIP_TOO_LONG", "This audio clip is longer than 5 minutes. Shorten the clip and try again.")
)

# The active model or agent driver does not accept audio input.
# words: draft
AUDIO_UNSUPPORTED: Sentence = (
    _i.Word("AUDIO_UNSUPPORTED", "This model doesn’t support audio. Choose another model or dictate instead.")
)

# The uploaded audio clip could not be parsed or is empty.
# words: draft
AUDIO_INVALID: Sentence = (
    _i.Word("AUDIO_INVALID", "This audio clip couldn’t be read. Record it again or dictate instead.")
)

# The uploaded audio clip uses a format other than audio/mp4.
# words: draft
AUDIO_BAD_FORMAT: Sentence = (
    _i.Word("AUDIO_BAD_FORMAT", "Only MP4 audio clips are supported. Record again or dictate instead.")
)
# Session move requested to the same computer that already holds it.
# words: draft
MOVE_SAME_PLACE: Sentence = _i.Word("MOVE_SAME_PLACE", "This session is already on this computer.")

# Session move requested while a run, check, landing, or restore is active.
# words: draft
MOVE_WHILE_WORKING: Sentence = _i.Word("MOVE_WHILE_WORKING", "Stop the session before moving it to another computer.")

# Folder has no Git remote and no target path was specified.
# words: draft
MOVE_NO_REMOTE_TARGET: Sentence = _i.Word("MOVE_NO_REMOTE_TARGET", "Pick a matching project folder on that computer before moving.")

# Target folder's canonical Git remote does not match the source project.
# words: draft
MOVE_REMOTE_MISMATCH: Sentence = _i.Word("MOVE_REMOTE_MISMATCH", "That folder doesn’t have the same Git remote.")

# Target computer is offline or missing its helper.
# words: draft
MOVE_TARGET_NOT_READY: Sentence = _i.Word("MOVE_TARGET_NOT_READY", "That computer isn’t ready to receive sessions yet.")

# Target computer lacks enough free disk space for the move.
# words: draft
MOVE_TARGET_LOW_DISK: Sentence = _i.Word("MOVE_TARGET_LOW_DISK", "That computer doesn’t have enough free disk space for this move.")

# Exported session archive exceeds the inline transport cap.
# words: draft
MOVE_BUNDLE_TOO_LARGE: Sentence = _i.Word("MOVE_BUNDLE_TOO_LARGE", "This session is too large to move right now.")

# Fork-on-reclaim requested on a session that is not interrupted or moved.
# words: draft
MOVE_NOT_INTERRUPTED: Sentence = _i.Word("MOVE_NOT_INTERRUPTED", "This session isn’t waiting for recovery.")

# Move or receive targeted a session already fenced as moved.
# words: draft
MOVE_ALREADY_MOVED: Sentence = _i.Word("MOVE_ALREADY_MOVED", "This session was already moved to another computer.")

# Move epoch, ID, or state does not match the stored fencing row.
# words: draft
MOVE_CONFLICT: Sentence = _i.Word("MOVE_CONFLICT", "This move no longer matches the session’s current state.")

# Incoming move archive failed SHA-256 verification.
# words: draft
MOVE_CHECKSUM_MISMATCH: Sentence = _i.Word("MOVE_CHECKSUM_MISMATCH", "Couldn’t verify the moved session. Nothing was changed. Try again.")

# Transport dropped mid-move.
# words: draft
MOVE_DROPPED: Sentence = _i.Word("MOVE_DROPPED", "Connection dropped during the move.")


# Write blocked while a session is transferring, verifying, or awaiting finalize.
# words: draft
def move_in_progress(place_name: str | None = None) -> Sentence:
    if place_name:
        return _i.t("move_in_progress", "Moving to {place_name}. Wait until it finishes.", place_name=place_name)
    return _i.t("move_in_progress.2", "Moving this session. Wait until it finishes.")


# Write blocked because another place owns this session.
# words: draft
def move_held_elsewhere(place_name: str | None = None) -> Sentence:
    if place_name:
        return _i.t("move_held_elsewhere", "This session is on {place_name}. Open it there or fork it here.", place_name=place_name)
    return _i.t("move_held_elsewhere.2", "This session is on another computer. Fork it here to keep working.")


# Move refused because Git history tracks one or more secret files.
# words: draft
def move_blocked_by_secrets(paths: list[str]) -> Sentence:
    shown = _i.listed(paths[:5])
    more = _i.t("move_blocked_by_secrets", " and {value} more", value=len(paths) - 5) if len(paths) > 5 else ""
    return _i.t("move_blocked_by_secrets.2", "Can’t move this session. Secrets tracked in Git: {shown}{more}.", shown=shown, more=more)

# words: draft
MOVE_HISTORY_SECRET: Sentence = _i.Word("MOVE_HISTORY_SECRET", "Can’t move this session. Project history may contain a secret.")


def multi_progress(step: str, name: str) -> str:
    action = {
        "commit": _i.t("multi_progress", "Committing"), "compare": _i.t("multi_progress.2", "Comparing"), "take_in": _i.t("multi_progress.3", "Taking in changes"),  # words: draft
        "check": _i.t("multi_progress.4", "Checking"), "prepare_merges": _i.t("multi_progress.5", "Preparing"), "apply_local": _i.t("multi_progress.6", "Merging"),  # words: draft
        "prove": _i.t("multi_progress.7", "Verifying lines"),  # words: draft
    }[step]
    return _i.t("multi_progress.8", "{action} {name}", action=action, name=name).strip()[:60]

RELATED_REQUESTS = _i.Word("RELATED_REQUESTS", "Related pull requests")  # words: draft
MULTI_PRIVATE = _i.Word("MULTI_PRIVATE", "Remove private values first.")  # words: draft
MULTI_REQUEST_FAILED = _i.Word("MULTI_REQUEST_FAILED", "Pushed, couldn’t open the pull request.")  # words: draft
MULTI_PUSH_FAILED = _i.Word("MULTI_PUSH_FAILED", "Couldn’t push. Check the remote branch.")  # words: draft
MULTI_LINK_FAILED = _i.Word("MULTI_LINK_FAILED", "Opened, couldn’t link the other pull requests.")  # words: draft


def disk_full(free: int | None) -> str:
    if free is None:
        return _i.t("disk_full", "Free up disk space on your computer to keep working.")  # words: draft
    return _i.t("disk_full.2", "Your computer has {megabytes} MB of free disk space and needs more to keep working.",  # words: draft
                megabytes=_i.number(free // 1_000_000))


DISK_PAUSED = _i.Word("DISK_PAUSED", "Stopped because your computer ran out of disk space")  # words: draft


def joined_clash(path: str, start: int, ours: int, theirs: int, sha: str, undone: bool) -> str:
    lines = f"{start}-{start + ours - 1}, {start + ours}-{start + ours + theirs - 1}"
    if undone:
        return _i.t("joined_clash.undone", "Check failed. Undid the clash fix in {path}, lines {lines}. See git show {sha}.",  # words: draft
                    path=path, lines=lines, sha=sha)
    return _i.t("joined_clash", "Resolved a clash in {path}, lines {lines}. See git show {sha}.",  # words: draft
                path=path, lines=lines, sha=sha)


SURE_MODE = _i.Word("SURE_MODE", "Commands and sends will follow your session mode again.")  # words: draft
CLAUDE_UNVERIFIED = _i.Word("CLAUDE_UNVERIFIED", "Your computer couldn’t verify Claude Code’s signature. Try updating the Claude app.")  # words: draft

SURE_LOCAL_MODEL = _i.Word("SURE_LOCAL_MODEL", "A model on this computer")  # words: draft
SURE_BYPASS = _i.Word("SURE_BYPASS", "The agent can read what you can read on this computer and change files outside this folder without asking.")  # words: draft
SURE_SEE = _i.Word("SURE_SEE", "It can see everything on the main screen while this computer is unlocked.")  # words: draft
SURE_CONTROL = _i.Word("SURE_CONTROL", "It can see your screen, type and click as you, including in Terminal.")  # words: draft
SURE_SCREEN_END = _i.Word("SURE_SCREEN_END", "Turn access off here at any time.")  # words: draft
SURE_ACTIONS = {
    "screen": _i.Word("sure.actions.screen", "Allow screen access"),  # words: draft
    "bypass": _i.Word("sure.actions.bypass", "Turn on Bypass"),  # words: draft
    "incoming": _i.Word("sure.actions.incoming", "Merge new changes into this copy"),  # words: draft
    "restore_mode": _i.Word("sure.actions.restore_mode", "Restore session mode"),  # words: draft
    "all_edits": _i.Word("sure.actions.all_edits", "Allow all file changes in this session"),  # words: draft
    "widget": _i.Word("sure.actions.widget", "Remove widget"),  # words: draft
    "edit_server": _i.Word("sure.actions.edit_server", "Change MCP server"),  # words: draft
    "disconnect": _i.Word("sure.actions.disconnect", "Disconnect account"),  # words: draft
    "commit": _i.Word("sure.actions.commit", "Commit on shared branch"),  # words: draft
    "merge": _i.Word("sure.actions.merge", "Merge"),  # words: draft
    "merge_all": _i.Word("sure.actions.merge_all", "Merge all"),  # words: draft
    "push": _i.Word("sure.actions.push", "Push"),  # words: draft
    "commit_push": _i.Word("sure.actions.commit_push", "Commit and push"),  # words: draft
    "pull": _i.Word("sure.actions.pull", "Open pull request"),  # words: draft
    "pulls": _i.Word("sure.actions.pulls", "Open pull requests"),  # words: draft
    "merge_pr": _i.Word("sure.actions.merge_pr", "Merge pull request"),  # words: draft
    "squash": _i.Word("sure.actions.squash", "Squash and merge"),  # words: draft
    "close_pr": _i.Word("sure.actions.close_pr", "Close pull request"),  # words: draft
    "reopen_pr": _i.Word("sure.actions.reopen_pr", "Reopen pull request"),  # words: draft
    "ready": _i.Word("sure.actions.ready", "Request review"),  # words: draft
    "auto_merge": _i.Word("sure.actions.auto_merge", "Change automatic merge"),  # words: draft
    "reviewers": _i.Word("sure.actions.reviewers", "Invite reviewers"),  # words: draft
    "base": _i.Word("sure.actions.base", "Change target branch"),  # words: draft
    "issue": _i.Word("sure.actions.issue", "Update issue"),  # words: draft
    "link_pr": _i.Word("sure.actions.link_pr", "Link pull request"),  # words: draft
    "publish": _i.Word("sure.actions.publish", "Publish project"),  # words: draft
    "undo_merge": _i.Word("sure.actions.undo_merge", "Undo merge"),  # words: draft
    "copy": _i.Word("sure.actions.copy", "Remove copy"),  # words: draft
    "delete_session": _i.Word("sure.actions.delete_session", "Delete session"),  # words: draft
    "comment": _i.Word("sure.actions.comment", "Delete comment"),  # words: draft
    "restore": _i.Word("sure.actions.restore", "Restore files"),  # words: draft
    "rewind": _i.Word("sure.actions.rewind", "Go back in the conversation"),  # words: draft
    "discard": _i.Word("sure.actions.discard", "Discard changes"),  # words: draft
    "stop_left": _i.Word("sure.actions.left", "Stop leftover commands"),  # words: draft
    "states": _i.Word("sure.actions.states", "Clear saved states"),  # words: draft
    "pack_git": _i.Word("sure.actions.pack_git", "Pack Git objects"),  # words: draft
    "space": _i.Word("sure.actions.space", "Delete folders"),  # words: draft
    "file": _i.Word("sure.actions.file", "Move to Trash"),  # words: draft
    "lines": _i.Word("sure.actions.lines", "Delete saved lines"),  # words: draft
    "keys": _i.Word("sure.actions.keys", "Change keys"),  # words: draft
    "folder": _i.Word("sure.actions.folder", "Remove folder"),  # words: draft
    "model": _i.Word("sure.actions.model", "Move to Trash"),  # words: draft
    "download": _i.Word("sure.actions.download", "Cancel download"),  # words: draft
    "index": _i.Word("sure.actions.index", "Clear list"),  # words: draft
    "night": _i.Word("sure.actions.night", "Start night"),  # words: draft
    "stop_night": _i.Word("sure.actions.stop_night", "Stop Night shift"),  # words: draft
    "night_task": _i.Word("sure.actions.night_task", "Remove task"),  # words: draft
    "stop": _i.Word("sure.actions.stop", "Stop program"),  # words: draft
    "install_agent": _i.Word("sure.actions.install_agent", "Install"),  # words: draft
    "update_agent": _i.Word("sure.actions.update_agent", "Update"),  # words: draft
    "terminal": _i.Word("sure.actions.terminal", "Close terminal"),  # words: draft
    "move": _i.Word("sure.actions.move", "Move session"),  # words: draft
    "reclaim": _i.Word("sure.actions.reclaim", "Recover session"),  # words: draft
    "install": _i.Word("sure.actions.install", "Install helper"),  # words: draft
    "uninstall": _i.Word("sure.actions.uninstall", "Remove helper"),  # words: draft
    "place": _i.Word("sure.actions.place", "Remove computer"),  # words: draft
    "port": _i.Word("sure.actions.port", "Forward port"),  # words: draft
    "guest": _i.Word("sure.actions.guest", "Create guest link"),  # words: draft
    "end_guest": _i.Word("sure.actions.end_guest", "Revoke guest link"),  # words: draft
    "pair": _i.Word("sure.actions.pair", "Allow full access"),  # words: draft
    "rights": _i.Word("sure.actions.rights", "Change access"),  # words: draft
    "device": _i.Word("sure.actions.device", "Remove device"),  # words: draft
    "unpair": _i.Word("sure.actions.unpair", "Unpair device"),  # words: draft
    "rotate": _i.Word("sure.actions.rotate", "Replace key"),  # words: draft
    "always": _i.Word("sure.actions.always", "Always allow"),  # words: draft
    "site": _i.Word("sure.actions.site", "Allow site"),  # words: draft
    "revoke": _i.Word("sure.actions.revoke", "Remove permission"),  # words: draft
    "trust": _i.Word("sure.actions.trust", "Allow commands"),  # words: draft
    "hook": _i.Word("sure.actions.hook", "Trust hook"),  # words: draft
    "access": _i.Word("sure.actions.access", "Change access"),  # words: draft
    "apps": _i.Word("sure.actions.apps", "Allow app use"),  # words: draft
    "apps_free": _i.Word("sure.actions.apps_free", "Allow without asking"),  # words: draft
    "allow_app": _i.Word("sure.actions.allow_app", "Allow app"),  # words: draft
    "revoke_app": _i.Word("sure.actions.revoke_app", "Remove permission"),  # words: draft
    "server": _i.Word("sure.actions.server", "Remove MCP server"),  # words: draft
    "stop_server": _i.Word("sure.actions.stop_server", "Stop MCP server"),  # words: draft
    "add_server": _i.Word("sure.actions.add_server", "Add tool server"),  # words: draft
    "agent": _i.Word("sure.actions.agent", "Remove agent"),  # words: draft
    "account": _i.Word("sure.actions.account", "Remove account"),  # words: draft
    "endpoint": _i.Word("sure.actions.endpoint", "Remove connection"),  # words: draft
    "rule": _i.Word("sure.actions.rule", "Delete rule"),  # words: draft
    "enable": _i.Word("sure.actions.enable", "Turn on rule"),  # words: draft
    "edit_rule": _i.Word("sure.actions.edit_rule", "Change rule"),  # words: draft
    "run_rule": _i.Word("sure.actions.run_rule", "Run rule"),  # words: draft
    "accept_rule": _i.Word("sure.actions.accept_rule", "Create rule"),  # words: draft
}

SURE_REVERT = _i.Word("SURE_REVERT", "You can revert the merge with Git.")  # words: draft
SURE_REVERT_MANY = _i.Word("SURE_REVERT_MANY", "You can revert the merges with Git.")  # words: draft
SURE_RESTORE = _i.Word("SURE_RESTORE", "Use “Undo restore” to bring the files back.")  # words: draft
SURE_REOPEN = _i.Word("SURE_REOPEN", "You can reopen the pull request.")  # words: draft
SURE_CLOSE = _i.Word("SURE_CLOSE", "You can close the pull request. Others may have seen it.")  # words: draft
SURE_EDITS = _i.Word("SURE_EDITS", "You can require approval for file changes again. Earlier edits will remain.")  # words: draft
SURE_SESSION_ACCESS = _i.Word("SURE_SESSION_ACCESS", "You can remove the permission. Earlier actions will remain.")  # words: draft
SURE_COPY_FILES = _i.Word("SURE_COPY_FILES", "The session won’t be deleted. Files only in the copy move to the Trash.")  # words: draft
SURE_RECONNECT = _i.Word("SURE_RECONNECT", "You can connect again.")  # words: draft
SURE_READD = _i.Word("SURE_READD", "You can add the folder again. Its files won’t be deleted.")  # words: draft

SURE_UNDO = {
    "file": _i.Word("sure.undo.file", "Use “Undo” or move it back from the Trash."),  # words: draft
    "model": _i.Word("sure.undo.model", "You can move it back from the Trash."),  # words: draft
    "apps": _i.Word("sure.undo.apps", "You can turn this off in the session."),  # words: draft
    "guest": _i.Word("sure.undo.guest", "You can revoke the link. Guests may keep what they read."),  # words: draft
    "allow_app": _i.Word("sure.undo.allow_app", "You can remove this permission in the session."),  # words: draft
    "enable": _i.Word("sure.undo.enable", "You can pause the rule. Steps already taken will remain."),  # words: draft
    "bypass": _i.Word("sure.undo.bypass", "You can turn Bypass off at any time."),  # words: draft
    "rights": _i.Word("sure.undo.rights", "You can change access again in Settings."),  # words: draft
    "pair": _i.Word("sure.undo.pair", "You can unpair the device in Settings."),  # words: draft
    "always": _i.Word("sure.undo.always", "You can remove this permission in the project."),  # words: draft
    "night": _i.Word("sure.undo.night", "You can stop Night shift. Finished work will remain."),  # words: draft
    "copy": _i.Word("sure.undo.copy", "The conversation won’t be deleted. The copy can’t be restored here."),  # words: draft
}

# The same switch for the whole Mac, on the settings page.
SURE_APPS_HERE = _i.Word("SURE_APPS_HERE", "You can turn this off in Settings.")  # words: draft
SURE_APPS_NEVER = _i.Word("SURE_APPS_NEVER", "Agents can use any app except password, banking and terminal apps. They won’t ask before they send, buy, publish or delete.")  # words: draft
SURE_APPS_SERIOUS = _i.Word("SURE_APPS_SERIOUS", "Agents can use any app except password, banking and terminal apps. They still ask before they send, buy, publish or delete.")  # words: draft
SURE_APPS_AGAIN = _i.Word("SURE_APPS_AGAIN", "You can change this in Settings.")  # words: draft
SURE_NO_UNDO = _i.Word("SURE_NO_UNDO", "This can’t be undone.")  # words: draft
SURE_UNDO_SESSION = _i.Word("SURE_UNDO_SESSION", "Use “Undo” before the session is deleted.")  # words: draft
SURE_CHANGED = _i.Word("SURE_CHANGED", "The action or its target changed. Review the new details.")  # words: draft
SURE_EXPIRED = _i.Word("SURE_EXPIRED", "Confirmation expired. Review the details again.")  # words: draft
SURE_NEEDS_YES = _i.Word("SURE_NEEDS_YES", "Review this action before continuing.")  # words: draft
SURE_UNAVAILABLE = _i.Word("SURE_UNAVAILABLE", "Couldn’t check the files. Nothing changed. Try again.")  # words: draft
SURE_DIRTY = _i.Word("SURE_DIRTY", "The project folder has uncommitted changes.")  # words: draft
SURE_CLASH = _i.Word("SURE_CLASH", "Other work changed the same files.")  # words: draft
SURE_MOVED = _i.Word("SURE_MOVED", "The target branch changed. Review the new details.")  # words: draft
SURE_LOST = _i.Word("SURE_LOST", "Some lines would be lost.")  # words: draft
SURE_AFTER_COPY = _i.Word("SURE_AFTER_COPY", "Removes the copy, and its branch if merged")  # words: draft
SURE_ON_MAC = _i.Word("SURE_ON_MAC", "Stays on this computer. Nothing is pushed.")  # words: draft
SURE_ELSEWHERE = _i.Word("SURE_ELSEWHERE", "Sends work outside this computer")  # words: draft
SURE_CHECK_WARNING = {
    "none": _i.Word("sure.check_warning.none", "No checks have run on this version."),  # words: draft
    "waiting": _i.Word("sure.check_warning.waiting", "This version is waiting for checks."),  # words: draft
    "looking": _i.Word("sure.check_warning.looking", "The files are still being checked."),  # words: draft
    "running": _i.Word("sure.check_warning.running", "Checks are still running on this version."),  # words: draft
    "failed": _i.Word("sure.check_warning.failed", "Checks failed on this version."),  # words: draft
    "old": _i.Word("sure.check_warning.old", "The files changed after the last checks."),  # words: draft
    "stopped": _i.Word("sure.check_warning.stopped", "Checks stopped before they finished."),  # words: draft
}
SURE_CHECKS = {
    "none": _i.Word("sure.checks.none", "No checks ran"),  # words: draft
    "old": _i.Word("sure.checks.old", "Files changed after checks"),  # words: draft
    "waiting": _i.Word("sure.checks.waiting", "Waiting for checks"),  # words: draft
    "looking": _i.Word("sure.checks.looking", "Checking files"),  # words: draft
    "running": _i.Word("sure.checks.running", "Running checks"),  # words: draft
    "stopped": _i.Word("sure.checks.stopped", "Checks stopped"),  # words: draft
    "passed": _i.Word("sure.checks.passed", "Checks passed"),  # words: draft
    "failed": _i.Word("sure.checks.failed", "Checks failed"),  # words: draft
}


def sure_failed(failed: int, total: int) -> str:
    return _i.t("sure.failed", "{failed} of {total} checks failed on this version.", failed=failed, total=total)  # words: draft


def sure_merge(branch: str) -> str:
    return _i.t("sure.merge", "Merge into {branch}?", branch=branch)  # words: draft


def sure_remove_merge(branch: str) -> str:
    return _i.t("sure.remove_merge", "Removes the merged changes from {branch}.", branch=branch)  # words: draft


def sure_undo_merge(branch: str) -> str:
    return _i.t("sure.undo", "Use “Undo merge” before {branch} changes or is pushed. The project folder must have no uncommitted changes.", branch=branch)  # words: draft


def sure_bypass(target: str) -> str:
    return _i.t("sure.bypass.question", "Turn on Bypass for “{target}”?", target=target)  # words: draft


def sure_screen(target: str) -> str:
    return _i.t("sure.screen", "Allow screen access for “{target}”?", target=target)  # words: draft


def sure_question(action: str, target: str) -> str:
    if not target:
        return _i.t("sure.ask", "{action}?", action=action)  # words: draft
    return _i.t("sure.question", "{action} “{target}”?", action=action, target=target)  # words: draft


def sure_changes(files: int, added: int | None, removed: int | None) -> str:
    if added is None or removed is None:
        return count(files, "file")
    return _i.t("sure.changes", "{files}, {added} added, {removed} removed",  # words: draft
                files=count(files, "file"), added=count(added, "line"), removed=_i.number(removed))


def sure_push(commits: int) -> str:
    return _i.t("sure.push", "Push {commits}", commits=count(commits, "commit"))  # words: draft


SOLVE_WAITING = _i.Word("SOLVE_WAITING", "Undo paused. Review the changes in the copy.")  # words: draft


CLONE_ADDRESS = _i.Word("CLONE_ADDRESS", "Enter owner/name or a Git address using HTTPS or SSH.")  # words: draft
CLONE_FAILED = _i.Word("CLONE_FAILED", "Git couldn’t fetch this project. Check the address and your Git sign-in on your computer.")  # words: draft
CLONE_TAKEN = _i.Word("CLONE_TAKEN", "That folder already exists. Choose another location.")  # words: draft
CLONE_STOPPED = _i.Word("CLONE_STOPPED", "Stopped fetching the project.")  # words: draft
CHECKPOINT_IGNORED: Sentence = _i.Word("CHECKPOINT_IGNORED", "Choose individual ignored files inside this project. Leave out links and private files.")  # words: draft
CHECKPOINT_MISSING: Sentence = _i.Word("CHECKPOINT_MISSING", "Couldn’t save all chosen files. Check the files, or update Hypergravity on your computer.")  # words: draft
CHECKPOINT_LIMIT: Sentence = _i.Word("CHECKPOINT_LIMIT", "Private files and ignored files outside the checkpoint can’t be restored.")  # words: draft
CHECKPOINT_SKIPPED: Sentence = _i.Word("CHECKPOINT_SKIPPED", "Can’t restore these ignored files.")  # words: draft

# Conversation forks. Each line is a draft.
MESSAGE_GONE = _i.Word("MESSAGE_GONE", "That message is no longer available. Refresh the conversation.")  # words: draft
THREAD_CHANGED = _i.Word("THREAD_CHANGED", "The conversation changed. Refresh it and choose again.")  # words: draft
NO_MESSAGE_FILES = _i.Word("NO_MESSAGE_FILES", "No file checkpoint for this message. Go back without restoring files.")  # words: draft
BRANCH_BUSY = _i.Word("BRANCH_BUSY", "Finish or stop the work and clear any questions and queued messages first.")  # words: draft
PARTIAL_REWIND = _i.Word("PARTIAL_REWIND", "Some files changed. The conversation is unchanged. Use “Undo restore” to bring the files back.")  # words: draft
FILES_NOT_REWOUND = _i.Word("FILES_NOT_REWOUND", "Couldn’t finish restoring files. The conversation is unchanged. Check Changes and “Undo”.")  # words: draft
REWIND_FILES = _i.Word("REWIND_FILES", "Files from before this request. Keep later edits and all commits.")  # words: draft
REWIND_CHAT = _i.Word("REWIND_CHAT", "Leave the files and commits alone.")  # words: draft
SAVED_THREAD = _i.Word("SAVED_THREAD", "The full conversation is saved in a linked session.")  # words: draft
FORK_MEMORY = _i.Word("FORK_MEMORY", "Other agents start fresh with a summary. Their private memory doesn’t carry over.")  # words: draft
OUTBOX_PRIVATE = _i.Word("OUTBOX_PRIVATE", "Check the waiting message for secrets before sending.")  # words: draft


def fork_title(title: str, saved: bool) -> str:
    if saved:
        return _i.t("fork.saved", "Before going back, {title}", title=title)  # words: draft
    return _i.t("fork.title", "Fork · {title}", title=title)  # words: draft


def rewind_point(number: int) -> str:
    return _i.t("fork.point", "Go back to just before message {number}.", number=number)  # words: draft


def rewind_path(path: str, kept: bool, removed: bool = False) -> str:
    name = clean_said(path)
    if removed:
        return _i.t("fork.remove", "Remove · {name}", name=name)  # words: draft
    if kept:
        return _i.t("fork.keep", "Keep as it is, {name}", name=name)  # words: draft
    return _i.t("fork.restore", "Restore · {name}", name=name)  # words: draft


def worker_not_ready(name: str) -> str:
    return _i.t("one.unavailable", "{name} isn’t ready. Choose another agent or model.", name=name)  # words: draft


def load_first(name: str) -> str:
    return _i.t("one.load", "Load {name} first.", name=name)  # words: draft


def cloned_folders(names: list[str]) -> str:
    return _i.t("copy.cloned", "Copied {folders}.", folders=", ".join(names))  # words: draft


# Request review page.
PAGE_NO_CHANGES: Sentence = _i.Word("page.no_changes", "No changes in this session yet.")  # words: draft


def page_words() -> dict[str, str]:
    """Localized UI strings embedded in the self-contained pull request page."""
    return {
        "added_count": _i.t("page.added_count", "{n} added", n="{n}"),  # words: draft
        "after": _i.t("page.after", "After"),  # words: draft
        "all_read": _i.t("page.all_read", "All {total} read", total="{total}"),  # words: draft
        "answer_done": _i.t("page.answer_done", "Done"),  # words: draft
        "answer_missing": _i.t("page.answer_missing", "Missing"),  # words: draft
        "answer_partly": _i.t("page.answer_partly", "Partly"),  # words: draft
        "answer_unsure": _i.t("page.answer_unsure", "Unsure"),  # words: draft
        "asked": _i.t("page.asked", "What was asked for"),  # words: draft
        "attention_asked": _i.t("page.attention_asked", "{answer}, “{quote}”", answer="{answer}", quote="{quote}"),  # words: draft
        "attention_check": _i.t("page.attention_check", "{name} failed", name="{name}"),  # words: draft
        "attention_check_other": _i.t("page.attention_check_other", "{name}, {state}", name="{name}", state="{state}"),  # words: draft
        "attention_risk": _i.t("page.attention_risk", "Risk in {file}, line {line}", file="{file}", line="{line}"),  # words: draft
        "attention_test": _i.t("page.attention_test", "{kind}, {name} in {file}", kind="{kind}", name="{name}", file="{file}"),  # words: draft
        "back": _i.t("page.back", "Back"),  # words: draft
        "before": _i.t("page.before", "Before"),  # words: draft
        "branch_into": _i.t("page.branch_into", "{branch} into {into}", branch="{branch}", into="{into}"),  # words: draft
        "called_by": _i.t("page.called_by", "Called by"),  # words: draft
        "check_blocked": _i.t("page.check_blocked", "Needs you"),  # words: draft
        "check_failed": _i.t("page.check_failed", "Failed"),  # words: draft
        "check_fallback": _i.t("page.check_fallback", "Check"),  # words: draft
        "check_old": _i.t("page.check_old", "Outdated"),  # words: draft
        "check_passed": _i.t("page.check_passed", "Passed"),  # words: draft
        "check_stopped": _i.t("page.check_stopped", "Stopped"),  # words: draft
        "checks_all_passed_one": _i.t("page.checks_all_passed_one", "1 check passed"),  # words: draft
        "checks_all_passed_other": _i.t("page.checks_all_passed_other", "All {n} checks passed", n="{n}"),  # words: draft
        "checks_attention": _i.t("page.checks_attention", "{count} of {total} checks need attention", count="{count}", total="{total}"),  # words: draft
        "checks_failed": _i.t("page.checks_failed", "{failed} of {total} checks failed", failed="{failed}", total="{total}"),  # words: draft
        "checks_heading": _i.t("page.checks_heading", "Checks"),  # words: draft
        "clear_search": _i.t("page.clear_search", "Clear"),  # words: draft
        "collapse_all": _i.t("page.collapse_all", "Collapse all"),  # words: draft
        "collapse_file": _i.t("page.collapse_file", "Collapse file"),  # words: draft
        "compare_slider": _i.t("page.compare_slider", "Compare before and after for {title}", title="{title}"),  # words: draft
        "compare_value": _i.t("page.compare_value", "{pct}% before", pct="{pct}"),  # words: draft
        "expand_all": _i.t("page.expand_all", "Expand all"),  # words: draft
        "expand_file": _i.t("page.expand_file", "Expand file"),  # words: draft
        "failed_count": _i.t("page.failed_count", "{n} failed", n="{n}"),  # words: draft
        "file_in_folder": _i.t("page.file_in_folder", "{file} in {folder}", file="{file}", folder="{folder}"),  # words: draft
        "file_one": _i.t("page.file_one", "{n} file", n="{n}"),  # words: draft
        "file_other": _i.t("page.file_other", "{n} files", n="{n}"),  # words: draft
        "files_heading": _i.t("page.files_heading", "Changed files"),  # words: draft
        "folded_default": _i.t("page.folded_default", "Folded"),  # words: draft
        "folded_limit": _i.t("page.folded_limit", "over the 20,000-line limit"),  # words: draft
        "folded_limit_one": _i.t("page.folded_limit_one", "1 file folded over the 20,000-line limit."),  # words: draft
        "folded_limit_other": _i.t("page.folded_limit_other", "{n} files folded over the 20,000-line limit.", n="{n}"),  # words: draft
        "folded_not_text": _i.t("page.folded_not_text", "not text"),  # words: draft
        "folded_reason": _i.t("page.folded_reason", "Folded, {reason}", reason="{reason}"),  # words: draft
        "folded_secret": _i.t("page.folded_secret", "kept on your computer"),  # words: draft
        "folder_one": _i.t("page.folder_one", "{n} folder", n="{n}"),  # words: draft
        "folder_other": _i.t("page.folder_other", "{n} folders", n="{n}"),  # words: draft
        "footer_keys": _i.t("page.footer_keys", "Press slash to search, arrow keys during walk, Escape to leave walk"),  # words: draft
        "hidden_one": _i.t("page.hidden_one", "1 file hidden"),  # words: draft
        "hidden_other": _i.t("page.hidden_other", "{n} files hidden", n="{n}"),  # words: draft
        "hunk_line": _i.t("page.hunk_line", "Line {n}", n="{n}"),  # words: draft
        "hunk_line_heading": _i.t("page.hunk_line_heading", "Line {n}, {heading}", n="{n}", heading="{heading}"),  # words: draft
        "image_failed": _i.t("page.image_failed", "Image couldn’t be loaded."),  # words: draft
        "in_this_change": _i.t("page.in_this_change", "In these changes"),  # words: draft
        "kind_added": _i.t("page.kind_added", "Added"),  # words: draft
        "kind_changed": _i.t("page.kind_changed", "Changed"),  # words: draft
        "kind_removed": _i.t("page.kind_removed", "Removed"),  # words: draft
        "kind_renamed": _i.t("page.kind_renamed", "Renamed"),  # words: draft
        "leave_walk": _i.t("page.leave_walk", "Leave walk"),  # words: draft
        "line_one": _i.t("page.line_one", "{n} line", n="{n}"),  # words: draft
        "line_other": _i.t("page.line_other", "{n} lines", n="{n}"),  # words: draft
        "line_ref": _i.t("page.line_ref", "{file}, line {line}", file="{file}", line="{line}"),  # words: draft
        "lines_ref": _i.t("page.lines_ref", "{file}, lines {first} to {last}", file="{file}", first="{first}", last="{last}"),  # words: draft
        "looks_heading": _i.t("page.looks_heading", "Before and after"),  # words: draft
        "map_heading": _i.t("page.map_heading", "Change map"),  # words: draft
        "map_summary": _i.t("page.map_summary", "{files} in {folders}, {added}, {removed}", files="{files}", folders="{folders}", added="{added}", removed="{removed}"),  # words: draft
        "mark_read": _i.t("page.mark_read", "Mark read"),  # words: draft
        "mark_unread": _i.t("page.mark_unread", "Mark unread"),  # words: draft
        "marked_read": _i.t("page.marked_read", "Read"),  # words: draft
        "match_one": _i.t("page.match_one", "1 match"),  # words: draft
        "match_other": _i.t("page.match_other", "{n} matches", n="{n}"),  # words: draft
        "min_sec_short": _i.t("page.min_sec_short", "{m} min {s} s", m="{m}", s="{s}"),  # words: draft
        "min_short": _i.t("page.min_short", "{m} min", m="{m}"),  # words: draft
        "min_word_one": _i.t("page.min_word_one", "1 minute"),  # words: draft
        "min_word_other": _i.t("page.min_word_other", "{m} minutes", m="{m}"),  # words: draft
        "needs_attention": _i.t("page.needs_attention", "Needs attention"),  # words: draft
        "next": _i.t("page.next", "Next"),  # words: draft
        "no_callers": _i.t("page.no_callers", "No callers listed."),  # words: draft
        "no_data": _i.t("page.no_data", "No pull request data found."),  # words: draft
        "no_line_changes": _i.t("page.no_line_changes", "No line changes in this file."),  # words: draft
        "note_bug": _i.t("page.note_bug", "Bug"),  # words: draft
        "note_gap": _i.t("page.note_gap", "Gap"),  # words: draft
        "note_idea": _i.t("page.note_idea", "Idea"),  # words: draft
        "note_note": _i.t("page.note_note", "Note"),  # words: draft
        "note_question": _i.t("page.note_question", "Question"),  # words: draft
        "note_risk": _i.t("page.note_risk", "Risk"),  # words: draft
        "note_test": _i.t("page.note_test", "Test"),  # words: draft
        "only_matters": _i.t("page.only_matters", "Only what matters"),  # words: draft
        "open_in_file": _i.t("page.open_in_file", "Open in file"),  # words: draft
        "outside_change": _i.t("page.outside_change", "Outside these changes"),  # words: draft
        "passed_count": _i.t("page.passed_count", "{n} passed", n="{n}"),  # words: draft
        "pull_request_host": _i.t("page.pull_request_host", "Pull request {n} on {host}", n="{n}", host="{host}"),  # words: draft
        "pull_request_num": _i.t("page.pull_request_num", "Pull request {n}", n="{n}"),  # words: draft
        "read_progress": _i.t("page.read_progress", "{done} of {total} read", done="{done}", total="{total}"),  # words: draft
        "read_progress_left": _i.t("page.read_progress_left", "{done} of {total} read, {left} left", done="{done}", total="{total}", left="{left}"),  # words: draft
        "removed_count": _i.t("page.removed_count", "{n} removed", n="{n}"),  # words: draft
        "renamed_from": _i.t("page.renamed_from", "Renamed from {path}", path="{path}"),  # words: draft
        "reset_read": _i.t("page.reset_read", "Reset read"),  # words: draft
        "resume_walk": _i.t("page.resume_walk", "Resume walk"),  # words: draft
        "root_folder": _i.t("page.root_folder", "Top level"),  # words: draft
        "search_empty": _i.t("page.search_empty", "No files match “{query}”.", query="{query}"),  # words: draft
        "search_label": _i.t("page.search_label", "Find file or word"),  # words: draft
        "search_matches_one": _i.t("page.search_matches_one", "1 matching file"),  # words: draft
        "search_matches_other": _i.t("page.search_matches_other", "{n} matching files", n="{n}"),  # words: draft
        "search_placeholder": _i.t("page.search_placeholder", "Find file or word"),  # words: draft
        "sec_short": _i.t("page.sec_short", "{s} s", s="{s}"),  # words: draft
        "sec_word_one": _i.t("page.sec_word_one", "1 second"),  # words: draft
        "sec_word_other": _i.t("page.sec_word_other", "{s} seconds", s="{s}"),  # words: draft
        "share_of_changes": _i.t("page.share_of_changes", "{pct}% of changes", pct="{pct}"),  # words: draft
        "show_more_files_one": _i.t("page.show_more_files_one", "Show 1 more file"),  # words: draft
        "show_more_files_other": _i.t("page.show_more_files_other", "Show {n} more files", n="{n}"),  # words: draft
        "show_unchanged_one": _i.t("page.show_unchanged_one", "Show 1 unchanged line"),  # words: draft
        "show_unchanged_other": _i.t("page.show_unchanged_other", "Show {n} unchanged lines", n="{n}"),  # words: draft
        "showing_hidden_file": _i.t("page.showing_hidden_file", "Cleared filter to show {file}", file="{file}"),  # words: draft
        "skip_to_changes": _i.t("page.skip_to_changes", "Skip to changes"),  # words: draft
        "skipped_count": _i.t("page.skipped_count", "{n} skipped", n="{n}"),  # words: draft
        "split": _i.t("page.split", "Split"),  # words: draft
        "sr_added": _i.t("page.sr_added", "Added"),  # words: draft
        "sr_removed": _i.t("page.sr_removed", "Removed"),  # words: draft
        "start_walk": _i.t("page.start_walk", "Walk through"),  # words: draft
        "state_closed": _i.t("page.state_closed", "Closed"),  # words: draft
        "state_merged": _i.t("page.state_merged", "Merged"),  # words: draft
        "state_open": _i.t("page.state_open", "Open"),  # words: draft
        "step_of": _i.t("page.step_of", "Step {n} of {total}", n="{n}", total="{total}"),  # words: draft
        "test_removed": _i.t("page.test_removed", "Test removed"),  # words: draft
        "test_skipped": _i.t("page.test_skipped", "Test skipped"),  # words: draft
        "test_weaker": _i.t("page.test_weaker", "Test weakened"),  # words: draft
        "took_min_one": _i.t("page.took_min_one", "took 1 minute"),  # words: draft
        "took_min_other": _i.t("page.took_min_other", "took {m} minutes", m="{m}"),  # words: draft
        "took_min_sec": _i.t("page.took_min_sec", "took {m} and {s}", m="{m}", s="{s}"),  # words: draft
        "took_sec_one": _i.t("page.took_sec_one", "took 1 second"),  # words: draft
        "took_sec_other": _i.t("page.took_sec_other", "took {s} seconds", s="{s}"),  # words: draft
        "touch_address": _i.t("page.touch_address", "Network"),  # words: draft
        "touch_agent": _i.t("page.touch_agent", "Agent"),  # words: draft
        "touch_auth": _i.t("page.touch_auth", "Sign-in"),  # words: draft
        "touch_build": _i.t("page.touch_build", "Build"),  # words: draft
        "touch_command": _i.t("page.touch_command", "Command"),  # words: draft
        "touch_database": _i.t("page.touch_database", "Database"),  # words: draft
        "touch_deleted": _i.t("page.touch_deleted", "Deleted"),  # words: draft
        "touch_function": _i.t("page.touch_function", "Function"),  # words: draft
        "touch_interface": _i.t("page.touch_interface", "Interface"),  # words: draft
        "touch_key": _i.t("page.touch_key", "Keys"),  # words: draft
        "touch_money": _i.t("page.touch_money", "Payment"),  # words: draft
        "touch_package": _i.t("page.touch_package", "Packages"),  # words: draft
        "touch_route": _i.t("page.touch_route", "Route"),  # words: draft
        "touch_setting": _i.t("page.touch_setting", "Setting"),  # words: draft
        "touch_table": _i.t("page.touch_table", "Table"),  # words: draft
        "touches_heading": _i.t("page.touches_heading", "What else uses this"),  # words: draft
        "untitled": _i.t("page.untitled", "Untitled pull request"),  # words: draft
        "view_list": _i.t("page.view_list", "List"),  # words: draft
        "view_map": _i.t("page.view_map", "Map"),  # words: draft
        "walk_first_heading": _i.t("page.walk_first_heading", "Where to start"),  # words: draft
        "walk_first_note": _i.t("page.walk_first_note", "Lines {first} to {last} in {file}, flagged for {reason}.", first="{first}", last="{last}", file="{file}", reason="{reason}"),  # words: draft
        "walk_first_note_single": _i.t("page.walk_first_note_single", "Line {first} in {file}, flagged for {reason}.", first="{first}", file="{file}", reason="{reason}"),  # words: draft
        "walk_heading": _i.t("page.walk_heading", "Walk through"),  # words: draft
        "walk_keys_hint": _i.t("page.walk_keys_hint", "Left and right arrows step through"),  # words: draft
        "walk_missing_lines": _i.t("page.walk_missing_lines", "Referenced lines aren’t in these changes."),  # words: draft
        "what_code": _i.t("page.what_code", "Code"),  # words: draft
        "what_docs": _i.t("page.what_docs", "Docs"),  # words: draft
        "what_made": _i.t("page.what_made", "Generated"),  # words: draft
        "what_picture": _i.t("page.what_picture", "Image"),  # words: draft
        "what_settings": _i.t("page.what_settings", "Settings"),  # words: draft
        "what_test": _i.t("page.what_test", "Test"),  # words: draft
    }


# Cloud sessions
CLOUD_UNAVAILABLE = _i.Word("cloud.unavailable", "Check the project and sign in to Claude Code again.")  # words: draft
CLOUD_UNCERTAIN = _i.Word("cloud.uncertain", "Delivery is uncertain. Check Claude’s page before sending again.")  # words: draft
CLOUD_IMPORT = _i.Word("cloud.import", "Check the pushed branch and GitHub access. Nothing was merged.")  # words: draft
CLOUD_SECRET = _i.Word("cloud.secret", "Check the message and project for secrets.")  # words: draft
CLOUD_MISSING = _i.Word("cloud.missing", "Cloud session not found.")  # words: draft
CLOUD_PUSH = _i.Word("cloud.push", "Couldn’t push. Check GitHub access and the branch.")  # words: draft
CLOUD_AGREE = _i.Word("cloud.agree", "Allow Claude’s cloud for this project first.")  # words: draft
CLOUD_TASK = _i.Word("cloud.task", "Start with a task description.")  # words: draft
CLOUD_ACCESS = _i.Word("cloud.access", "Couldn’t check GitHub. Try again.")  # words: draft
CLOUD_BRANCH = _i.Word("cloud.branch", "Push this branch to GitHub first.")  # words: draft


__getattr__ = _i.constants(globals())

SNIPPET_REFUSED = _i.Word("snippet.refused", "Use a new name and plain text without secrets or commands.")  # words: draft

READ_AGAIN = _i.Word("READ_AGAIN", "Models will read conversations again. Your messages won’t be deleted.")  # words: draft

LOOSE_OBJECTS = _i.Word("LOOSE_OBJECTS", "Git will pack loose objects for the whole project, including checkpoints.")  # words: draft

KEEP_CHECKPOINTS = _i.Word("KEEP_CHECKPOINTS", "All checkpoints stay available.")  # words: draft

LEFT_COMMANDS = _i.Word("LEFT_COMMANDS", "Only commands left running from an earlier run of Hypergravity will stop. Unsaved work may be lost.")  # words: draft

DOCTOR_HELPER = _i.Word("doctor.helper", "Hypergravity on this computer is responding.")  # words: draft

DOCTOR_DATABASE = _i.Word("doctor.database", "Conversations passed the storage check.")  # words: draft

DOCTOR_WAIT = _i.Word("doctor.wait", "The storage check needs more time. Try again when this computer is less busy.")  # words: draft

DOCTOR_DATABASE_BAD = _i.Word("doctor.databaseBad", "Couldn’t check conversations. Keep a backup and restart Hypergravity.")  # words: draft

DOCTOR_GIT = _i.Word("doctor.git", "Git support is ready.")  # words: draft

DOCTOR_GIT_BAD = _i.Word("doctor.gitBad", "Git support isn’t responding. Reopen Hypergravity.")  # words: draft


def doctor_ready(name: str) -> str:
    return _i.t("doctor.ready", "{name} is ready.", name=name)  # words: draft


def doctor_sign(name: str) -> str:
    return _i.t("doctor.sign", "{name} is signed out. Sign in from Settings, Agents.", name=name)  # words: draft


def doctor_agent_bad(name: str) -> str:
    return _i.t("doctor.agentBad", "{name} isn’t ready. Review it in Settings, Agents.", name=name)  # words: draft

DOCTOR_NONE = _i.Word("doctor.none", "No external agents are set up.")  # words: draft

DOCTOR_AGENTS_WAIT = _i.Word("doctor.agentsWait", "Agent checks haven’t finished. Check again in Settings, Agents.")  # words: draft

DOCTOR_PHONE_UNUSED = _i.Word("doctor.phoneUnused", "No devices are paired.")  # words: draft

DOCTOR_PHONE = _i.Word("doctor.phone", "This computer has an address for paired devices.")  # words: draft

DOCTOR_PHONE_BAD = _i.Word("doctor.phoneBad", "Paired devices can’t reach this computer. Connect to the same Wi-Fi.")  # words: draft

DOCTOR_OFF = _i.Word("doctor.off", "The relay is off.")  # words: draft

DOCTOR_RELAY = _i.Word("doctor.relay", "The relay is connected.")  # words: draft

DOCTOR_RELAY_BAD = _i.Word("doctor.relayBad", "The relay is disconnected. Check your internet connection.")  # words: draft

DOCTOR_DRIVE = _i.Word("doctor.drive", "A model folder isn’t available. Reconnect its drive, or check Settings, Models.")  # words: draft

DOCTOR_MODELS_BAD = _i.Word("doctor.modelsBad", "A model can’t run on this computer. Review it in Settings, Models.")  # words: draft

DOCTOR_MODELS = _i.Word("doctor.models", "Model folders are available.")  # words: draft

DOCTOR_EXTERNAL = _i.Word("doctor.external", "Models on this computer use LM Studio.")  # words: draft

DOCTOR_NO_DISK = _i.Word("doctor.noDisk", "Couldn’t measure free disk space. Check Storage in System Settings.")  # words: draft

DOCTOR_DISK_BAD = _i.Word("doctor.diskBad", "Not enough free disk space for new messages. Free up disk space in Settings, This computer.")  # words: draft

DOCTOR_DISK = _i.Word("doctor.disk", "Enough free disk space to save messages.")  # words: draft

DOCTOR_COPIES_BAD = _i.Word("doctor.copiesBad", "A copy has no session. Review its folder before removing it.")  # words: draft

DOCTOR_COPIES = _i.Word("doctor.copies", "No abandoned session copies were found.")  # words: draft

DOCTOR_COPIES_WAIT = _i.Word("doctor.copiesWait", "Couldn’t check copies. Try again when the drive is available.")  # words: draft

DOCTOR_LEFT = _i.Word("doctor.left", "Commands are still running after a restart. Review them before stopping them.")  # words: draft

DOCTOR_PROCESSES = _i.Word("doctor.processes", "No commands were left running from an earlier run of Hypergravity.")  # words: draft

DOCTOR_NO_MODELS = _i.Word("doctor.empty", "No models are set up on this computer.")  # words: draft


def other_processes(ids: str) -> str:
    return _i.t("process.other", "This also stops programs outside this session ({ids}).", ids=ids)  # words: draft
