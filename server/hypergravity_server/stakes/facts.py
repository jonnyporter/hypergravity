"""What goes in and what comes out. Everything here is data. The words a person reads are written elsewhere."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Fact:
    """One thing that a step does.

    kind      reads writes moves deletes replaces: a file. fetches sends: a host. publishes pays gives_access
              changes_setting starts_later runs_project runs_unknown stops. types: a page can read what is
              typed, this alone is no reason to ask. unclear: nobody can know, see REASONS
    name      what it happens to: a path, a host, a program, a button
    where     the part of the command it comes from, or the title of the window
    more      sends: what goes out. unclear: one of the REASONS. Else a word on how
    is_outside  for a file: not in the project
    is_kept   for a file that goes away: Git has its contents, or a build makes it again
    """

    kind: str
    name: str = ""
    where: str = ""
    more: str = ""
    is_outside: bool = False
    is_kept: bool = False
    is_watched: bool = False  # Only for an unclear control in the live app.


# Why something is unclear, and what is true then.
REASONS = {
    "no_action": "The step names no action, or more than one",
    "not_understood": "The command, the look or the arguments are written in a way that this can't read",
    "too_long": "It is longer or deeper than what is looked through",
    "failed": "Looking at it went wrong",
    "unknown_program": "name is a program or tool whose doings are not known here",
    "unknown_option": "name is an option or a way to use the program that is not known here",
    "unknown_value": "name stands for text that is only known when it runs",
    "unknown_folder": "It is not certain in which folder this runs",
    "unseen_code": "name is code that is not looked into",
    "unreadable": "name is a file that says what would happen, and it can't be read",
    "missing": "name is a file that would run, and it isn't there now",
    "changed_before": "An earlier part of the same command may change name",
    "variable": "The variable name can change what a program does",
    "git_config": "The setting name of this copy lets Git start a program or go elsewhere",
    "no_name": "The control has no name, or one that can't be read, in an app where that matters",
    "final": "The button name confirms something, and what is not said",
    "incomplete": "The window could not be read completely, and the button name goes on with something",
    "unknown_word": "The window shows an amount of money or a loss, and the button name is no word that is known here",
    "link": "The link name leads out of the app, and its address is not shown",
    "drop": "What happens when something is dropped on name is not known",
}
_MOST_FACTS = 200


@dataclass
class Effects:
    """What a step would do, as far as it can be known without doing it."""

    why: list[Fact] = field(default_factory=list)
    commands: list[list[str | None]] = field(default_factory=list)  # each program with its arguments, None where one is not known
    folders: list[Path | None] = field(default_factory=list, repr=False)
    made: set[str] = field(default_factory=set)  # files that were not there before, or were the agent's own

    def add(self, kind: str, name: str = "", where: str = "", more: str = "", **marks: bool) -> None:
        found = Fact(kind, name[:300], where[:200], more[:200], **marks)
        if len(self.why) < _MOST_FACTS:
            if found not in self.why:
                self.why.append(found)
        elif kind != "reads" and self.why[-1].kind != "unclear":
            self.why.append(Fact("unclear", more="too_long"))

    def unclear(self, reason: str, name: str = "", where: str = "", *, is_watched: bool = False) -> None:
        """Nobody knows. Ask unless the person is watching the control."""
        assert reason in REASONS
        self.add("unclear", name, where, reason, is_watched=is_watched)

    def of(self, *kinds: str) -> list[Fact]:
        return [fact for fact in self.why if fact.kind in kinds]

    sure = property(lambda self: not self.of("unclear", "runs_unknown"))
    reads = property(lambda self: self.of("reads"))
    writes = property(lambda self: self.of("writes"))
    deletes = property(lambda self: self.of("deletes", "replaces"))
    sends = property(lambda self: self.of("sends"))
    publishes = property(lambda self: self.of("publishes"))
    pays = property(lambda self: self.of("pays"))
    starts_later = property(lambda self: self.of("starts_later"))
    gives_access = property(lambda self: self.of("gives_access"))
    changes_setting = property(lambda self: self.of("changes_setting"))
    runs_unknown = property(lambda self: self.of("runs_unknown"))


# What runs a command. Only a Mac has zsh for it.
SHELL = "zsh" if sys.platform == "darwin" else "bash"

Own = dict[str, tuple[int, int]]  # path, then the time and the size that the file had when the agent was done with it


def note(effects: Effects, own: Own) -> None:
    """To be called when a step has run: remembers the files that the agent made. As long as nobody else changes them, the agent
    may write over them and take them away again without a question."""
    for path in effects.made:
        try:
            info = os.lstat(path)
            own[path] = (info.st_mtime_ns, info.st_size)
        except OSError:
            own.pop(path, None)


@dataclass
class Step:
    """A command, a tool with its arguments, or a step in an app. The fields for apps are those of the hands.

    own   the files that the agent made in this session, see note()"""

    command: str | None = None
    folder: Path | None = None
    project: Path | None = None
    shell: str = SHELL
    name: str = ""
    arguments: dict[str, Any] = field(default_factory=dict)
    app: dict[str, str] = field(default_factory=dict)
    window: Any = None
    do: str = ""
    given: Any = None
    thing: Any = None
    means: Any = None
    look: Any = None
    said: Any = None
    own: Own = field(default_factory=dict)
    # Set by the desk only for the app the hands identified for this live message.
    pointed: bool = False


@dataclass(frozen=True)
class Outside:
    """Something that was read in this session and that neither the person nor the project wrote."""

    source: str
    text: str
    at: Any = None


@dataclass
class Verdict:
    stakes: set[str]  # sends buys deletes publishes changes_setting gives_access unclear
    needs_yes: bool
    why: list[Fact]  # what the question is about, the heaviest first. Empty when nothing is asked
    effects: Effects
    matched: str = ""  # a piece of text from outside that turns up in what the step does
