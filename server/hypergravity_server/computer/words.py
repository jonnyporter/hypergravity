"""Every text about work in other apps that a person reads, on the Mac, on the iPhone and on the window itself.

These are drafts. Whoever writes the final ones can change every text here and nothing else: the names and the arguments
stay. No other file makes such a text, and the tests take theirs from here.

What holds for all of them:
- A `Title` asks for a yes or a no and ends with a question mark. 60 characters at most, and the important words first.
- A `Sentence` stands alone, with its period. 160 characters at most.
- A `Button` has three words at most. It says what happens when it is pressed.
- A `Line` stands in a list or beside a picture. 60 characters at most and no period at the end.
- Names of apps, buttons, fields and files are put in as they are, cut with an ellipsis where they are long.

What is true whenever one of them is shown: the agent works in the background. Nothing comes to the front, and the
pointer and the keyboard stay with the person. They can stop it at any time with Esc three times, with Control and Esc,
on the mark on the window, in the menu bar and in the conversation.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ..platform.names import here
from .looks import cut

Title = Sentence = Button = Line = str

LIST_OPEN: Sentence = "A list opened. Which option would you like?"  # words: draft
LIST_CLOSED: Sentence = "The list closed and nothing was chosen. Which option would you like?"  # words: draft
UNCONFIRMED: Sentence = "I couldn’t confirm the change in the window."  # words: draft
NO_CALL: Sentence = "I couldn’t make that step clear enough to run."  # words: draft


def observed(name: str, value: str | None, proposed: str) -> Sentence:
    """Say just what the check established. Never add private text from the window to the reply."""
    def brief(text: str) -> bool:
        return (bool(text.strip()) and len(text) <= 40 and text.casefold() in proposed.casefold()
                and all(c.isalnum() or c in " -" for c in text))

    if value is None:
        return f'The window now shows “{name}”.' if brief(name) else "A new item appeared in the window."  # words: draft
    if brief(name) and brief(value):
        return f"{name} is now {value}."  # words: draft
    return "I can see the new value in the window."  # words: draft


# ---------------------------------------------------------------- the mark on the window and in the menu bar

# On the window that an agent works in, small and quiet at the right end of its title. It is there from the first step
# in this window until the work on the message is over. 26 characters at most, or it covers the title.
MARK: Line = "Hypergravity works here"

# The button beside it, and the only entry of the menu in the menu bar. It ends the work of every session in every app
# within half a second. What was done stays done.
STOP: Button = "Stop"

# ---------------------------------------------------------------- may it use this app


# The first time a session wants to look at an app. Nothing has been read from this app yet. The agent waits, for hours
# if need be. Apps for passwords, banks and commands never get this far, they are not offered at all.
def use_app(app: str) -> Title:
    return f"Use {cut(app, 40)}?"


# Below that title. True for every app and every answer.
USE_APP: Sentence = "It can read its windows and work in them. It asks again before it sends, buys or deletes something."

# The answers, in this order. The first holds until the work on this message is over, the second as long as the session
# is there, the third for every session in the same project folder, and the person can take it back in the settings.
ONCE: Button = "This time"
# In place of the first two in the question for an app, because three buttons are quicker to read than four. It holds as long
# as the session is there.
ALLOW: Button = "Allow"
FOR_THE_TASK: Button = "In this session"
IN_THE_PROJECT: Button = "Always here"
NO: Button = "Don't allow"

# ---------------------------------------------------------------- a new site


def _cut_site(site: str, longest: int) -> str:
    """In one line, cut at the front when long, because the end of a host names who runs it."""
    line = " ".join(site.replace('"', "'").split())
    return line if len(line) <= longest else "…" + line[-(longest - 1) :].lstrip()


# Before the first press, write, choose, keys or drag in a web page of a site that this session may not use in this app
# yet. The app is already allowed, and looking, scrolling and waiting need no yes. `site` is empty when a browser page
# has no known site. A long host is cut at its front, because its end counts. 60 characters at most.
def use_site(site: str, app: str) -> Title:
    if not site:
        return f"Use an unknown page in {cut(app, 30)}?"  # words: draft
    return f"Use {_cut_site(site, 31)} in {cut(app, 20)}?"  # words: draft


# Below that title when the site is known. True for every site and every answer: the yes holds for this session and this
# app only, and risky steps still ask. 160 characters at most.
USE_SITE: Sentence = "It can work in pages on this site for this session. It still asks before it sends, buys or deletes something."  # words: draft

# Below that title when a browser page has no known site. Allowing it covers unknown pages in this app for this session,
# and risky steps still ask. 160 characters at most.
USE_UNKNOWN_SITE: Sentence = (
    "This page has no known site. It can work in unknown pages in this app for this session. "  # words: draft
    "It still asks before it sends, buys or deletes something."  # words: draft
)


# The site and app for the list of everything that is allowed. Shown beside a button that takes the yes back when a site
# was allowed for the session or run. A long host is cut at its front, because its end counts. 54 characters at most.
def site_in(site: str, app: str) -> Line:
    shown = _cut_site(site, 30) if site else "Unknown page"  # words: draft
    return f"{shown} in {cut(app, 20)}"  # words: draft

# ---------------------------------------------------------------- a step that can't be taken back

# The verb for each kind of step, for the title below.
_VERBS = {"press": "Press", "choose": "Choose", "keys": "Press", "drag": "Drag to", "write": "Write in"}


# Before a step that sends, buys, deletes, publishes, changes a setting or gives access, or where nobody can say what it
# does. A picture of the window stands beside it, taken right before, and everything is filled in already. `what` is the
# name of the button or the command as it stands in the app, and it can be empty. The step is done only if the window
# still says the same when the person answers.
def do_step(do: str, what: str, app: str) -> Title:
    name = cut(what, 30)
    return f"{_VERBS.get(do, 'Go on with')} {name or 'a button without a name'} in {cut(app, 20)}?"


# Below that title: what is at stake, one sentence for each. At least one of them is always there.
AT_STAKE: dict[str, Sentence] = {
    "sends": "This sends something to others.",
    "buys": "This buys something or pays for it.",
    "deletes": "This deletes something.",
    "publishes": "This shows something to everybody.",
    "changes_setting": "This changes a setting.",
    "gives_access": "This gives somebody or something access.",
    "unclear": "Nobody can say for sure what this does.",
}

# Shown below the title of a step question instead of `AT_STAKE["unclear"]` when the judge can say why nobody can tell
# what the step does. Everything in the window is prepared already, and nothing was done yet. One sentence for each
# reason, 160 characters at most. `AT_STAKE["unclear"]` stays for any other unclear reason.
UNCLEAR: dict[str, Sentence] = {
    "no_name": "This has no readable name, so nobody can tell what it does.",  # words: draft
    "final": "This confirms something without saying what happens.",  # words: draft
    "unknown_word": "Its name is not known here, so nobody can tell what it does.",  # words: draft
    "link": "This link may lead elsewhere, and where it goes is not shown.",  # words: draft
    "drop": "Nobody can tell what happens when this is dropped there.",  # words: draft
    "unseen_code": "This may start a program or run code that was not checked.",  # words: draft
    "unknown_option": "This key, command or address does something that is not known here.",  # words: draft
    "incomplete": "Not everything in the window could be read, so something may be missing.",  # words: draft
    "too_long": "There was too much here to check all of it.",  # words: draft
    "not_understood": "This step could not be read well enough to check what it does.",  # words: draft
    "failed": "Checking what this does went wrong, so nobody could judge it.",  # words: draft
}

# Added when the question comes a second time, because the window has changed between the picture and the answer. Nothing
# was done yet.
HAS_CHANGED: Sentence = "The window has changed since you were asked. Please look again."

# The answers to such a question. There is no "always" here on purpose.
DO_IT: Button = "Go ahead"
DO_NOT: Button = "Don't"

# ---------------------------------------------------------------- after it has read something from outside


# Added to every question above once the session has read something that somebody else wrote: a mail, a chat, a web page.
# Below it stand the places and the beginning of each text. Such a text may try to give orders, and the person sees here
# whether the step could come from it.
def has_read(places: Sequence[str]) -> Sentence:
    shown = ", ".join(cut(place, 40) for place in places[:3])
    return f"It has read what others wrote: {shown}{' and more' if len(places) > 3 else ''}."


# Added behind `has_read` on a step question when a piece of text from what others wrote turns up in the step itself, such
# as an address or a file name. The session has already read that text, and nothing in the decision depends on it. `piece`
# is cut with an ellipsis after 60 characters, so the sentence is 120 characters at most.
def from_outside(piece: str) -> Sentence:
    return f'"{cut(piece, 60)}" from what it read turns up in this step.'  # words: draft


# When it wants to type for the first time into an app that was allowed before it read something from outside. After a yes
# it may type there as often as it needs.
def type_in(app: str) -> Title:
    return f"Type in {cut(app, 40)}?"


# ---------------------------------------------------------------- the clipboard, files and scripts

# When it wants to copy, cut or paste in another app. The clipboard belongs to the person: something they copied would be
# read or replaced. After a yes it may do so until the work on this message is over, or in this session.
USE_CLIPBOARD: Title = "Use the clipboard?"
CLIPBOARD: Sentence = "It would read or replace what you copied last."


# When it wants to open a file that is not in the project, with an app it may use. After a yes it may open every file in
# this folder in this app until the work on this message is over, or in this session. `folder` is only the last part of
# the path. The whole path of the first file stands below.
def open_files(folder: str, app: str) -> Title:
    return f"Open files from {cut(folder, 24)} in {cut(app, 20)}?"


# The same as a name, for the list of everything that is allowed. "Files from" stands before it there.
def folder_in(folder: str, app: str) -> Line:
    return f"{cut(folder, 24)} in {cut(app, 20)}"


OPEN_FILES: Sentence = "They are not in this project. It can read whatever you let it open."


# Before a script (AppleScript) that may do more than read. The whole script stands below, nothing of it is left out.
# `apps` are the ones it talks to, and there can be none.
def run_script(apps: Sequence[str]) -> Title:
    return f"Run this script in {cut(' and '.join(apps), 40)}?" if apps else "Run this script?"


SCRIPT: Sentence = "It may change, send or delete something in these apps, and there is no picture of it before."

# ---------------------------------------------------------------- the person has to do something, or did


# The answer to all questions of this part. The agent looks at the window again and goes on from there. It does not start
# over.
GO_ON: Button = "Go on"


# The person clicked or typed in the window that an agent works in. It stopped there at once, and its step was not done.
def you_are_there(app: str) -> Sentence:
    return f"You are using {cut(app, 40)}. It waits until you are done there."


# The agent asks the person to do something only they can do. `what` is its own sentence, so it stands in quotes and can
# be as long as the agent made it, 200 characters at most. `app` is empty when it is not about a window.
def please_do(app: str, what: str) -> Sentence:
    asked = cut(what, 200)
    return f'In {cut(app, 40)}: "{asked}"' if app else f'"{asked}"'


# macOS keeps all keys for a password field while somebody types in it, in any app. The agent waited for a minute.
PASSWORD_IS_TYPED: Sentence = here("A password field is in use, so macOS lets nobody else type. Leave the field, then go on.")

# macOS has not allowed it to work in other apps yet. macOS shows its own question on the Mac at the same moment, and a
# button beside this one leads to the switch in the settings. The work goes on by itself as soon as it is switched on. This
# happens once, the first time an agent uses an app.
NEEDS_PERMISSION: Sentence = "Allow Hypergravity Hands in your computer’s settings so it can work in your apps."

# ---------------------------------------------------------------- what it does right now, beside the session


def works_in(app: str) -> Line:
    return f"Works in {cut(app, 40)}"


def looks_at(app: str) -> Line:
    return f"Looks at {cut(app, 40)}"


# The Mac is locked. Work goes on by itself as soon as somebody unlocks it.
WAITS_FOR_UNLOCK: Line = "Waits until the computer is unlocked"

# A password is being typed somewhere. It goes on by itself when the field is left.
WAITS_FOR_PASSWORD: Line = "Waits while a password is typed"

# ---------------------------------------------------------------- the steps, one line each, beside the small pictures


# A step that was done, in the past. `name` is what stands on the thing, or empty.
def did(do: str, given: dict[str, Any], name: str, option: str = "") -> Line:
    name = cut(name, 30)
    match do:
        case "press":
            return f"Pressed {name or 'something without a name'}"
        case "write":
            if "text" not in given:
                return f"Typed in {name or 'a field'}"
            text = cut(str(given["text"]), 24)
            return (f"Typed {text}" if text else "Emptied") + (f" in {name}" if name and text else f" {name}" if name else "")
        case "choose":
            return f"Chose {cut(option, 30)}" + (f" in {name}" if name else "")
        case "scroll":
            return f"Scrolled {given.get('to') or 'down'}"
        case "drag":
            return f"Dragged {name or 'something'}"
        case "keys":
            return f"Pressed {cut(str(given.get('keys') or 'keys'), 24)}" + (f" for {name}" if name else "")
        case "wait_for":
            return f"Waited for {cut(str(given.get('text') or name), 30)}"
        case "open":
            return f"Opened {name}"
        case "script":
            return "Ran a script"
        case "hand_over":
            return "You did a part"
    return "Looked at the window"


# The same step when it was not done: the person said no, a rule forbids it, or it did not work.
def did_not(line: Line) -> Line:
    return f"Not done: {line[0].lower()}{line[1:]}"


# The same step when it was begun and nobody saw its end: the person came to the window, the Mac was locked, or the app gave
# no answer. The agent looks again before it goes on.
def maybe(line: Line) -> Line:
    return f"Maybe done: {line[0].lower()}{line[1:]}"


# ---------------------------------------------------------------- what a session may do


# One line for everything the person said yes to for longer than one step. A button beside it takes the yes back. `kind` is
# app, clipboard, typing, files or site, and `name` the app, `folder_in` or `site_in`. 60 characters at most.
def may(kind: str, name: str) -> Line:
    match kind:
        case "clipboard":
            return "The clipboard"
        case "typing":
            return f"Typing in {cut(name, 40)}"
        case "files":
            return f"Files from {cut(name, 48)}"
    return cut(name, 60)


# The two switches of macOS, with a button beside each that brings up the question of macOS. The first one is needed for
# everything, the second only for pictures.
PERMISSIONS: dict[str, tuple[Line, Sentence]] = {
    "accessibility": ("Use your apps", here("macOS calls this Accessibility. Without it no agent can use another app.")),
    "screen": ("See their windows", here("macOS calls this Screen Recording. Without it there are no pictures, only words.")),
}

# In the list of everything that is always allowed, in place of a project folder: what was said in work that belongs to no
# project. It holds for all such work. 40 characters at most.
WITHOUT_PROJECT: Line = "Work without a project"  # words: draft

# When somebody wants to see the window it works in, and there is none right now.
NO_WINDOW: Sentence = "It works in no window right now."

# When somebody wants to allow an app that is not on this Mac, or one of those that are never offered.
NO_SUCH_APP: Sentence = "This app is missing or unavailable on this computer."

# ---------------------------------------------------------------- the work list


# At the end, and all the time beside the session. The helper counts, not the agent. `left` can be 0.
def counted(done: int, skipped: int, failed: int, left: int) -> Line:
    total = done + skipped + failed + left
    parts = [f"{done} of {total} done"]
    parts += [f"{skipped} skipped"] if skipped else []
    parts += [f"{failed} did not work"] if failed else []
    parts += [f"{left} left"] if left and done + skipped + failed else []
    return ", ".join(parts)


# ---------------------------------------------------------------- when the hands themselves are missing

# The part of the app that works in other apps is not there. That only happens when the app was not put together right.
NO_HANDS: Sentence = "The part of Hypergravity that works in other apps is missing. Install Hypergravity again."

# It ended by itself in the middle of a step. It starts again with the next step, and the agent looks again first.
HANDS_ENDED: Sentence = "The part that works in other apps stopped by itself. It starts again now."

# It ended three times within a minute. It is tried again after a minute.
HANDS_KEEP_ENDING: Sentence = "The part that works in other apps keeps stopping. Hypergravity tries it again in a minute."

# An app did not answer for half a minute. Nothing more was done in it.
TOOK_TOO_LONG: Sentence = "The app did not answer in time."

# Another session of Hypergravity works in this app right now. One app belongs to one session at a time.
APP_IS_BUSY: Sentence = "Another session works in this app right now."
