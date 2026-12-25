"""Every text about the work of a session, and about who can work here, that a person reads in the
iPhone app, the Mac app and `hyg`.

These are drafts. Whoever writes the final ones can change every text here and nothing else: the
names and the arguments stay. No other file makes such a text, and the tests take theirs from here.

What holds for all of them:
- A `Line` stands under the title of a session in a list. 60 characters at most and no period at the
  end. The important words come first, because the iPhone cuts the end.
- A `Button` has three words at most. It says what happens when it is pressed.
- A `Note` stands small next to a button. 60 characters at most.
- A `Part` is a piece of a line. What it goes into stands in its comment.
- A `Sentence` stands alone, with its period. 160 characters at most.
- What stands between backticks is shown as code.
- Names of sessions, agents, branches, files and commands are put in as they are. A line that gets
  too long through them is cut at a word, with an ellipsis.
"""

from __future__ import annotations

from pathlib import Path

from .hyg.words import count

Line = Button = Note = Part = Sentence = str


def _large(branch: str) -> str:
    """A branch at the start of a line. Only the usual names are words that can be written large."""
    return branch.capitalize() if branch in ("main", "master") else branch


def _files(paths: list[str]) -> str:
    first = Path(paths[0]).name
    return first if len(paths) == 1 else f"{first} and {len(paths) - 1} more"


# ------------------------------------------------------------------ it is over

# A new session. Nobody has written to it yet. No button.
NOTHING_ASKED: Line = "Nothing asked yet"

# It answered and changed no file, and nobody has opened the session since. No button.
ANSWERED_UNREAD: Line = "Answered, not read yet"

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


# It worked right on main. Everything is committed, but the commits are not on the server (GitHub)
# yet. The button is "Push".
def only_on_this_mac(commits: int) -> Line:
    return f"{count(commits, 'commit')} {'is' if commits == 1 else 'are'} only on this Mac"


# The work is finished: it was merged, and every line it added was found in main. `lines` can be 0
# or 1, for example when it only deleted something.
def all_in_main(lines: int, branch: str) -> Line:
    return f"All {lines} lines are in {branch}" if lines > 1 else f"All of it is in {branch}"


# It was merged, but someone has changed the files so much since that not every line can be followed.
# Nothing has to be wrong.
def merged_but_unclear(branch: str) -> Line:
    return f"Merged into {branch}, but not every line was found"


# ------------------------------------------------------------ it needs a person


# It was merged, but some lines it added are not in main, for example because a clash was sorted out
# wrongly. The most serious line of all. The button shows the lines.
def lines_lost(lines: int, branch: str) -> Line:
    return f"{count(lines, 'line')} did not arrive in {branch}"


# Main has changed the same lines as this work since it began, so the two cannot be merged without a
# decision. `files` are the files with such lines, one at least.
def main_changed_same_lines(branch: str, files: list[str]) -> Line:
    return f"{_large(branch)} changed the same lines, in {_files(files)}"


# The person pressed Stop, and files were changed before that. `step` is a text of `step_of_plan`,
# or None without a plan.
def you_stopped_it(files: int, step: str | None) -> Line:
    return f"You stopped it{f' at {step}' if step else ''}, {count(files, 'file')} changed"


# The person pressed Stop before it changed anything.
YOU_STOPPED_IT_EARLY: Line = "You stopped it, nothing was changed"

# The person pressed Stop, in a session from an older version. Whether files were changed is unknown.
YOU_STOPPED_IT: Line = "You stopped it"


# It ended with an error. `reason` is the first sentence of what the agent or the server said.
def failed(reason: str) -> Line:
    return f"Stopped: {reason}"


# It ended with an error that says nothing.
FAILED: Line = "Stopped, something went wrong"


# It worked for as many turns as one message allows, and is not done. `turns` is a number, or empty.
def too_many_turns(turns: str) -> Line:
    return f"Reached its limit of {turns} turns" if turns else "Reached its limit of turns"


# Its last answer was longer than the model can write at once.
CUT_OFF: Line = "Its answer got too long and was cut off"

# Hypergravity was closed, or the Mac was turned off, while it was working.
INTERRUPTED: Line = "Cut off when Hypergravity closed"

# It ended without saying or changing anything.
WITHOUT_ANSWER: Line = "Stopped without an answer"


# ------------------------------------------------------ the limit is used up


# The plan the person pays for allows no more for now, and the time of the new start is known.
# `name` is the agent (Claude Code, Codex, Antigravity), `at` a text of `at_a_time`.
def limit_starts_again(name: str, at: str) -> Line:
    return f"{name} starts again {at}"


# The same, and another agent could take over. `left` is how much of its limit it has left, in
# percent. Shown only if it fits, otherwise the line above.
def limit_and_who_is_left(name: str, at: str, other: str, left: int) -> Line:
    return f"{name} starts again {at}. {other} has {left}% left"


# The same, and nobody knows when it starts again.
def limit_used_up(name: str) -> Line:
    return f"{name} has used up its limit"


# The time of the new start has come, and nobody asked for it to go on by itself.
def limit_is_over(name: str) -> Line:
    return f"{name} can go on again"


# The person chose to wait. It goes on by itself at that time.
def goes_on_at(at: str) -> Line:
    return f"Goes on {at}"


# It went on by itself at that time, and the limit was still used up. It waits once more.
def still_used_up(at: str) -> Line:
    return f"Still used up, goes on {at}"


# How a time is said. Goes into the lines and buttons about limits. `time` looks like 4:00 PM.
# `day` is None for today, "tomorrow", a weekday (Monday), or a date (Jan 4).
def at_a_time(time: str, day: str | None) -> Part:
    return f"{day} at {time}" if day else f"at {time}"


# Goes into `at_a_time` for the day after today.
TOMORROW: Part = "tomorrow"


# ------------------------------------------------ what it does at this moment

# The agent has not said yet what it does.
WORKS: Line = "Works"


# Added to any of the lines below while the agent follows a plan. The two together have 60
# characters at most, and `doing` is what gets cut.
def with_step(doing: str, step: str) -> Line:
    return f"{doing}, {step}"


# How far it is in its plan. Goes into `with_step` and `you_stopped_it`.
def step_of_plan(number: int, of: int) -> Part:
    return f"step {number} of {of}"


# The chat says what an agent does with one of the words on the left, sometimes with more after it,
# such as "Thinking, 12K tokens so far", "Reading 42K tokens", "Starting Claude Code", "Loading
# (name of a model)", "Trying again, number 2", "Shortening what was said so far", "Choosing the next
# step" or "Writing importer.py, 40 lines". In the list the word on the right stands for it.
DOES: dict[str, Part] = {
    "Choosing": "Chooses",
    "Loading": "Loads",
    "Reading": "Reads",
    "Running": "Runs",
    "Shortening": "Shortens",
    "Starting": "Starts",
    "Thinking": "Thinks",
    "Trying": "Tries",
    "Writing": "Writes",
}

# It writes what the person will read, not a file.
WRITES_ANSWER: Line = "Writes its answer"


# It runs a command in the terminal. The command can be cut. None if it is not known yet.
def runs(command: str | None) -> Line:
    return f"Runs `{command}`" if command else "Runs a command"


# It writes a whole file. In this and the next ones None means that the name is not known yet.
def writes(file: str | None) -> Line:
    return f"Writes {file or 'a file'}"


# It changes a part of a file.
def changes(file: str | None) -> Line:
    return f"Changes {file or 'a file'}"


# It reads a file.
def reads(file: str | None) -> Line:
    return f"Reads {file or 'a file'}"


# It looks at the names of the files in a folder.
def looks_around(folder: str | None) -> Line:
    return f"Looks around in {folder or 'the folder'}"


# It searches names or contents of files for a text.
def looks_for(what: str | None) -> Line:
    return f"Looks for `{what}`" if what else "Looks for something"


# It asks Git what is different.
LOOKS_AT_CHANGES: Line = "Looks at the changes"

# It ticks off a step of its plan, or writes a new one.
UPDATES_PLAN: Line = "Updates the plan"


# It searches the web.
def searches_web(what: str | None) -> Line:
    return f"Searches the web for {what or 'something'}"


# It opens a web page. `page` is the address without https://.
def reads_page(page: str | None) -> Line:
    return f"Reads {page or 'a web page'}"


# It has given a part of the work to a helper of its own. `task` is what the helper is to do.
def has_helper(task: str | None) -> Line:
    return f"Has a helper for {task or 'a part of it'}"


# It uses a tool that Hypergravity does not know. `tool` is the name the agent gives it.
def uses(tool: str) -> Line:
    return f"Uses {tool}"


# --------------------------------------------- it asks before it does something

# The line of a session that waits for a yes. The buttons are "Allow", "No" and, for a command,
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
    return f"Deletes the empty folder {name}"


# Goes into `deletes_files` when a command deletes in two places.
def in_two_places(one: str, two: str) -> Part:
    return f"{one} and {two}"


# The same for three or more.
def in_places(number: int) -> Part:
    return f"{number} places"


# `git reset --hard`: every change that is not in a commit is gone.
THROWS_AWAY: Line = "Throws away what is not committed"

# `git push --force`: what is on the server (GitHub) is replaced.
OVERWRITES_SERVER: Line = "Overwrites the branch on the server"

# `git push`: others can see it from then on.
PUSHES: Line = "Pushes to the server"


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
    return f"Wants to run `{command}`"


# It wants to make a file that is not there yet. `file` is its name, or where it is if that is not in
# the folder of the session. None if it is not known.
def wants_to_write(file: str | None) -> Line:
    return f"Wants to write {file or 'a file'}"


# It wants to change a file that is there.
def wants_to_change(file: str | None) -> Line:
    return f"Wants to change {file or 'a file'}"


# It wants to open a web page. `page` is the address without https://.
def wants_to_open(page: str | None) -> Line:
    return f"Wants to open {page or 'a web page'}"


# It wants to search the web.
def wants_to_search_web(what: str | None) -> Line:
    return f"Wants to search the web for {what or 'something'}"


# It wants to use a tool that Hypergravity does not know.
def wants_to_use(tool: str) -> Line:
    return f"Wants to use {tool}"


# --------------------------------------------------------------------- buttons

# It is working, or waits for something. Ends the work. What is changed stays changed.
STOP: Button = "Stop"

# It asks before it does something. Yes, this one time.
ALLOW: Button = "Allow"

# No. The agent hears that and goes on without it.
REFUSE: Button = "No"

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
    return f"Go on {at}"


# It ended with an error. Sends the same message once more.
TRY_AGAIN: Button = "Try again"

# It was stopped or cut off before it was done. The agent goes on with what is still open.
GO_ON: Button = "Go on"

# Puts the files of the session back to how they were before its last message. Can itself be undone.
UNDO_CHANGES: Button = "Undo changes"

# Lines did not arrive in main. Shows which ones, and where they were lost.
SHOW_LOST: Button = "Show them"

# Main changed the same lines. The agent of the session takes both changes in, and says how.
FIX_CLASH: Button = "Sort it out"

# The same. Shows both sides next to each other and changes nothing.
SHOW_CLASH: Button = "Show both"

# Files were changed. Opens them.
SHOW_CHANGES: Button = "Look at them"

# Files were changed right on main. Makes a commit of them.
COMMIT: Button = "Commit"


# The work is in a copy of its own. Commits it, takes in what is new in main, and merges it.
def merge_into(branch: str) -> Button:
    return f"Merge into {branch}"


# Instead of merging it: puts it on GitHub, for others to look at first.
PULL_REQUEST: Button = "Pull request"

# No checks are chosen for the project. Opens the list of what was found (tests, build and so on).
CHOOSE_CHECKS: Button = "Choose checks"

# It worked right on main, and the commits are only on this Mac. Sends them to the server.
PUSH: Button = "Push"


# The work was merged into main on this Mac. Sends main to the server.
def push_branch(branch: str) -> Button:
    return f"Push {branch}"


# The work is in main. Its own copy of the folder is no longer needed. Shown as plain words, not as
# a filled button.
REMOVE_COPY: Button = "Remove its copy"


# ----------------------------------------------------------------------- notes


# Next to "Use Codex": how much of its limit is left, in percent.
def has_left(name: str, left: int) -> Note:
    return f"{name} has {left}% left"


# Next to "Merge into main": main has new commits that this work does not have yet. They are taken in
# first. They touch other lines, so nothing is in the way.
def takes_in_first(commits: int, branch: str) -> Note:
    return f"Takes in {count(commits, 'new commit')} from {branch} first"


# Next to "Merge into main": another session has changed the same lines and is not in main yet. This
# one can be merged now. The other one (`title`) then has to deal with it.
def other_takes_it_in(title: str) -> Note:
    return f"{title} then has to take it in"


# --------------------------------------------------------- who can work here

# These stand under the name of an agent (Claude Code, Codex, Antigravity) in the list of all agents,
# where one also signs in. The Mac app and the iPhone app show the same text. `name` is the agent, and
# `typed` is something to type in Terminal on the Mac. The Mac app also has that command alone, with a
# button that copies it.


# Its program is not on this Mac. The button opens the page of the maker, where one gets it.
def not_installed(name: str) -> Sentence:
    return f"{name} is not installed on this Mac."


# Its program is there, but nobody is signed in to it. The button "Sign in" stands next to it.
def not_signed_in(name: str, typed: str) -> Sentence:
    return f"{name} is not signed in. Sign in here, or run `{typed}` in Terminal."


# The same for one that a person can only sign in to on the Mac (Antigravity). The iPhone shows this
# too, and has no button there.
def not_signed_in_mac_only(name: str, typed: str) -> Sentence:
    return f"{name} is not signed in. Sign in on the Mac, here or with `{typed}` in Terminal."


# The same. The program is part of an app of the maker (`app`, such as ChatGPT), and whoever signs in
# to the app is signed in here too.
def not_signed_in_app(name: str, app: str) -> Sentence:
    return f"{name} is not signed in. Sign in here, or in the {app} app."


# The same for Claude Code. There is no button that signs in, because its maker wants people to do
# that themselves. A few seconds after they have, the agent is ready here without another click.
def sign_in_yourself(name: str, typed: str) -> Sentence:
    return f"{name} is not signed in. Run `{typed}` in Terminal, and it is ready here by itself."


# The program is there but older than what Hypergravity can work with. The command updates it.
def too_old(name: str, version: str, typed: str) -> Sentence:
    return f"{name} {version} is too old for Hypergravity. Run `{typed}` in Terminal."


# The same. The program is part of an app of the maker, so a newer app is needed. The button opens
# the page where one gets it.
def too_old_app(app: str) -> Sentence:
    return f"The {app} app on this Mac is too old for Hypergravity. Get the newest one."


# The program is there but does not start. `cause` is what it said last, without a period. It can be
# missing.
def does_not_start(name: str, cause: str | None) -> Sentence:
    return f"{name} does not start: {cause}." if cause else f"{name} does not start."


# The program starts, but says nothing in time.
def does_not_answer(name: str) -> Sentence:
    return f"{name} does not answer."


# The program starts, but cannot work. `cause` is what it said, without a period.
def has_a_problem(name: str, cause: str) -> Sentence:
    return f"{name} has a problem: {cause}."


# The program is newer than the one Hypergravity was made for, and lacks something that Hypergravity
# uses. `part` is the name of that, for the person who reports it. Only a newer Hypergravity helps.
# Can also stand under an agent that still works, because the rest of it does.
def no_longer_has(name: str, version: str, part: str) -> Sentence:
    return f"{name} {version} no longer has `{part}`. Hypergravity needs an update for that."


# The program starts, but Hypergravity does not understand its answers. Only a newer Hypergravity
# helps.
def answers_differently(name: str, version: str) -> Sentence:
    return f"{name} {version} answers in a way that is new to Hypergravity, which needs an update for that."


# The agent works, but it does not tell its models in a way that Hypergravity understands. One can
# only work with the one it picks itself.
TELLS_NO_MODELS: Sentence = "It does not say which models it has, so it picks one itself."

# The agent works, but it does not tell how much of the plan is used.
TELLS_NO_LIMITS: Sentence = "It does not say how much of your plan is used."


# In a conversation: nothing happens with the message, because nobody is signed in to the agent.
def sign_in_first(name: str) -> Sentence:
    return f"{name} is not signed in. Sign in to it, then try again."


# --------------------------------------------------------------- signing in

# These stand in the same place while a person signs in to an agent. `maker` is OpenAI or Google.


# The person pressed "Sign in". For a second or two nothing more is known.
def asks_the_maker(maker: str) -> Sentence:
    return f"Asks {maker} for the page."


# The page of the maker has just opened in the browser of this Mac. It waits until the person has
# signed in there. The button is "Cancel", and there is a way to open the page again.
def page_is_open(maker: str) -> Sentence:
    return f"Sign in on the page of {maker} that has opened in your browser."


# The same, but the browser could not be opened. The link to the page stands next to it.
def open_the_page(maker: str) -> Sentence:
    return f"Open the page of {maker} and sign in there."


# The person signs in on the iPhone, or on another device. The link to the page and the code stand
# next to it.
def type_the_code(maker: str) -> Sentence:
    return f"Open the page of {maker}, sign in there and type this code."


# Nobody signed in for `minutes`, for example because the page was closed. The button is "Sign in"
# again.
def nobody_signed_in(minutes: int) -> Sentence:
    return f"Nobody signed in within {minutes} minutes. You can start again."


# The maker did not let the person in, or the person said no there. The button is "Sign in" again.
def not_let_in(maker: str) -> Sentence:
    return f"{maker} did not finish the sign in. You can start again."


# The same, with what the maker's program said about it. `cause` has no period at the end.
def not_let_in_because(maker: str, cause: str) -> Sentence:
    return f"{maker} did not finish the sign in: {cause}."


# The maker's program wanted to open a page that does not belong to the maker. It was not opened.
def not_a_page_of(maker: str) -> Sentence:
    return f"The page to sign in is not one of {maker}, so it was not opened."


# Only on the iPhone. The ChatGPT account does not allow to sign in with a code. A person can turn
# that on, or sign in on the Mac, where no code is needed.
NO_CODES_ALLOWED: Sentence = (
    "Your ChatGPT account allows no codes yet. "
    "Turn on device code login in its security settings, or sign in on the Mac."
)

# Google wants a plan that contains Antigravity.
NEEDS_A_PLAN: Sentence = "Google says that this account has no plan with Antigravity."


# Someone asked for a code, but this agent can only be signed in to with a page on the Mac.
def only_on_the_mac(name: str) -> Sentence:
    return f"{name} can only be signed in to on the Mac."


# Someone pressed "Sign in" on a screen that was not up to date. Nothing was done.
def already_signed_in(name: str) -> Sentence:
    return f"{name} is already signed in."


# --------------------------------------------------- what is sent to the agent

# These stand in the conversation as if the person had written them.

# The person pressed "Go on", "Try again" or "Use Codex", or the time to go on by itself has come.
GO_ON_MESSAGE: Sentence = "Go on with what is still open."


# ------------------------------------------------- when a step cannot be done

# An app or `hyg` showed a button that is no longer there, because something has happened since.
# Nothing was done. The new state is shown together with this.
NOT_OFFERED: Sentence = "Something has changed since. Look at it again."

# Someone tried a step in the terminal that has to be looked at in the app.
NEEDS_THE_APP: Sentence = "This has to be looked at in the app."


# ------------------------------------------------------------- when Git fails us

# Hypergravity has a part of its own that reads Git. These stand where something was asked of it.

# It was not installed with the app, or is broken.
NO_ENGINE: Sentence = "The part of Hypergravity that reads Git is not there."

# It has ended three times within a minute.
ENGINE_KEEPS_ENDING: Sentence = "The part of Hypergravity that reads Git ended several times. It tries again in a minute."

# It ended before it could answer.
ENGINE_ENDED: Sentence = "The part of Hypergravity that reads Git ended."

# It took more than a minute, for example in a very large folder.
TOOK_TOO_LONG: Sentence = "It took too long to look at the folder."

# It did not say what was wrong.
UNKNOWN_PROBLEM: Sentence = "It did not say what was wrong."
