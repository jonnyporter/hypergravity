"""`hyg`: reads the command line and starts what it asks for."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import difflib
import re
import shlex
import sys

from .. import __version__
from .. import words as texts
from . import commands as c
from . import work
from .mac import HygProblem, Mac
from .screen import Keyboard, Screen

HELP = """\
hyg, Hypergravity in the terminal

  hyg "fix the failing test"      a new session in this folder
  hyg ask "why is it slow?"       an answer, nothing is changed
  hyg plan "split the importer"   a plan first, nothing is changed yet
  hyg                             a conversation here
  hyg go "now the docs too"       go on with the last session of this folder
  git diff | hyg "review this"    what is piped in goes along

Choices for a session
  -a, --agent NAME     claude, codex, antigravity, or mac for a model on this Mac
  -m, --model NAME     one of its models, part of the name is enough
      --mode MODE      ask, plan, agent (asks before each change) or auto (never asks)
      --copy           work in a copy of its own, on a new Git branch
      --edits          change files without asking, still ask before commands
      --effort LEVEL   how long it thinks: low, medium, high, xhigh
  -C, --folder PATH    another folder
  -d, --detach         leave it working and come back at once
      --thoughts       show what it thinks
      --json           one event per line, for scripts

Sessions
  hyg ls               all sessions, --here for this folder
  hyg watch            look on while it works
  hyg stop             end the work

What it changed
  hyg diff             every change that is not committed, --names for the files
  hyg commit           -m "message", --push
  hyg push
  hyg merge            bring the work of a copy into the folder it came from
  hyg pr               open a pull request, --title, --body, --draft
  hyg back             put the files back to before a message, --undo

{finished}

This Mac
  hyg status           model, memory, relay and what works right now
  hyg agents           who can work here, sign-in NAME to sign in to one
  hyg models           models on this Mac
  hyg load NAME        --context 64 for 64K tokens
  hyg unload
  hyg get [WORDS]      models from huggingface.co that suit this Mac, or one by its name
                       --helper NAME for what makes a model here write faster
  hyg downloads        pause, resume or cancel, and the name
  hyg trash NAME       move a model to the Trash
  hyg pair             the code for your phone
  hyg open [FOLDER]    the app

These take the last session of this folder, or the one you name after the command by its
title or the letters in front of it in hyg ls. Ctrl-C ends the work, once more leaves.
If your words begin like a command, write: hyg run "stop the timer when the page closes"
""".replace("{finished}", texts.HELP_WITH_FINISHED_WORK)


# These take a message.
_STARTS = ("run", "ask", "plan")
_OTHER_NAMES = {"list": "ls", "sessions": "ls", "mac": "status", "checks": "check", "ps": "running"}
# These are commands alone or with the number of a session. With other words they begin a task: hyg fix the importer
_ALSO_TASKS = {"check", "fix"}
_IS_ID = re.compile(r"[0-9a-f]{4,32}")


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        raise HygProblem(f"{message[0].upper()}{message[1:]}. All commands: hyg help")


def _session_choices(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("words", nargs="*")
    parser.add_argument("-a", "--agent", choices=sorted(c.AGENTS))
    parser.add_argument("-m", "--model")
    parser.add_argument("--mode", choices=list(c.MODES))
    parser.add_argument("--copy", action="store_true")
    parser.add_argument("--edits", action="store_true")
    parser.add_argument("--effort", choices=["low", "medium", "high", "xhigh"])
    parser.add_argument("-d", "--detach", action="store_true")
    parser.add_argument("--thoughts", action="store_true")
    parser.add_argument("--json", action="store_true")


def _parsers() -> dict[str, tuple[argparse.ArgumentParser, c.Command]]:
    made: dict[str, tuple[argparse.ArgumentParser, c.Command]] = {}

    def add(name: str, command: c.Command, *, on_session: bool = False) -> argparse.ArgumentParser:
        parser = _Parser(prog=f"hyg {name}", add_help=False, allow_abbrev=False)
        parser.add_argument("-C", "--folder")
        if on_session:
            parser.add_argument("session", nargs="*")
        made[name] = (parser, command)
        return parser

    _session_choices(add("run", c.run))
    for mode in _STARTS[1:]:
        parser = add(mode, c.run)
        _session_choices(parser)
        parser.set_defaults(mode=mode)
    go = add("go", c.go)
    _session_choices(go)
    go.add_argument("-s", "--session", nargs=1)
    ls = add("ls", c.ls)
    ls.add_argument("--all", action="store_true")
    ls.add_argument("--here", action="store_true")
    ls.add_argument("--json", action="store_true")
    watch = add("watch", c.watch, on_session=True)
    watch.add_argument("--thoughts", action="store_true")
    watch.add_argument("--json", action="store_true")
    add("stop", c.stop, on_session=True)
    add("diff", c.diff, on_session=True).add_argument("--names", action="store_true")
    commit = add("commit", c.commit, on_session=True)
    commit.add_argument("-m", "--message")
    commit.add_argument("--push", action="store_true")
    add("push", c.push, on_session=True)
    add("merge", c.merge, on_session=True)
    pr = add("pr", c.pr, on_session=True)
    pr.add_argument("--title")
    pr.add_argument("--body")
    pr.add_argument("--draft", action="store_true")
    add("back", c.back, on_session=True).add_argument("--undo", action="store_true")
    check = add("check", work.check, on_session=True)
    check.add_argument("--list", action="store_true")
    check.add_argument("--choose", action="store_true")
    check.add_argument("--add", nargs=1)
    check.add_argument("--only", nargs=1)
    check.add_argument("--again", action="store_true")
    land = add("land", work.land, on_session=True)
    land.add_argument("-m", "--message")
    for name, command in (("fix", work.fix), ("clash", work.clash), ("clean-up", work.clean_up)):
        add(name, command, on_session=True)
    project = add("project", work.project)
    project.add_argument("where", nargs="*")
    project.add_argument("--all", action="store_true")
    running = add("running", work.running)
    running.add_argument("--stop", type=int, metavar="PORT")
    running.add_argument("--force", action="store_true")
    for name in ("check", "clash", "fix", "land", "clean-up", "project", "running"):
        made[name][0].add_argument("--json", action="store_true")
    add("status", c.status)
    agents = add("agents", c.agents)
    agents.add_argument("what", nargs="*")
    agents.add_argument("--code", action="store_true")
    add("models", c.models)
    load = add("load", c.load)
    load.add_argument("name", nargs="+")
    # 0 is as much as there is room for.
    load.add_argument("--context", type=int, default=0)
    add("unload", c.unload)
    # A name on huggingface.co, words to look for, or nothing for a few that suit this Mac.
    get = add("get", c.get)
    get.add_argument("name", nargs="*")
    # The helper model for one that is here already.
    get.add_argument("--helper", action="store_true")
    add("downloads", c.downloads).add_argument("do", nargs="*")
    add("trash", c.trash).add_argument("name", nargs="+")
    add("pair", c.pair)
    add("open", c.open_here).add_argument("where", nargs="*")
    return made


def read(argv: list[str]) -> tuple[str, argparse.Namespace, c.Command]:
    """The command, what was chosen, and what does it."""
    parsers = _parsers()
    if argv:
        argv = [_OTHER_NAMES.get(argv[0], argv[0]), *argv[1:]]
    if len(argv) == 1 and argv[0].isalpha() and argv[0] not in parsers:
        # One word alone is more likely a slip than a task.
        if near := difflib.get_close_matches(argv[0], parsers, n=1, cutoff=0.7):
            raise HygProblem(f"There is no command {argv[0]}. Was it hyg {near[0]}? To send the word: hyg run {argv[0]}")
    is_command = bool(argv) and argv[0] in parsers
    if is_command and argv[0] in _ALSO_TASKS and len(argv) > 1 and not (argv[1].startswith("-") or _IS_ID.fullmatch(argv[1])):
        is_command = False
    name = argv[0] if is_command else "run"
    rest = argv[1:] if is_command else argv
    parser, command = parsers[name]
    args = parser.parse_intermixed_args(rest)
    if name in (*_STARTS, "go"):
        args.text = " ".join(args.words).strip()
    return name, args, command


async def _do(args: argparse.Namespace, command: c.Command, screen: Screen) -> int:
    keyboard = Keyboard.find()
    try:
        async with await Mac.reach(say=screen.status) as mac:
            screen.status(None)
            return await command(c.Desk(mac, screen, keyboard, args))
    finally:
        screen.status(None)
        screen.end_answer()
        if keyboard is not None:
            keyboard.close()


def _start(args: argparse.Namespace, command: c.Command, screen: Screen) -> int:
    try:
        return asyncio.run(_do(args, command, screen))
    except HygProblem as exc:
        screen.say(screen.bad("hyg: ") + str(exc))
        return c.FAILED
    except KeyboardInterrupt:
        screen.say("")
        return 130


def _one_message() -> str:
    """What someone types, also when it is pasted and has several lines."""
    import select

    lines = [input("> ")]
    while True:
        more = []
        while select.select([sys.stdin], [], [], 0.05)[0]:
            line = sys.stdin.readline()
            if not line:
                break
            more.append(line.rstrip("\n"))
        if more:
            # The last line of a paste has no return, so it still waits to be read.
            lines += [*more, input("")]
        elif lines[-1].endswith("\\"):
            lines[-1] = lines[-1][:-1]
            lines.append(input("  "))
        else:
            return "\n".join(lines).strip()


def talk(first: argparse.Namespace, screen: Screen) -> int:
    """A conversation: one message after the other in the same session."""
    with contextlib.suppress(ImportError):
        import readline  # noqa: F401  (arrow keys and earlier lines)

    screen.say(screen.dim("What should be done? /help for the commands, /new for a new session, Ctrl-D leaves."))
    session: str | None = None
    parsers = _parsers()

    async def turn(desk: c.Desk) -> int:
        nonlocal session
        if session is None:
            session = (await c.begin(desk))["id"]
        return await c.follow(desk, {"id": session}, desk.args.text)

    while True:
        sys.stderr.write("\n")
        sys.stderr.flush()
        try:
            words = _one_message()
        except EOFError:
            screen.say("")
            return c.DONE
        except KeyboardInterrupt:
            continue
        name, *rest = words[1:].split(maxsplit=1) if words.startswith("/") and len(words) > 1 else [""]
        if not words:
            continue
        if name in ("quit", "exit"):
            return c.DONE
        if name == "help":
            screen.say(HELP)
        elif name == "new":
            session = None
            screen.say(screen.dim("The next message starts a new session."))
        elif name in parsers and name not in (*_STARTS, "go"):
            try:
                _, args, command = read([name, *shlex.split(rest[0] if rest else "")])
            except (HygProblem, ValueError) as exc:
                screen.say(str(exc))
                continue
            if session and hasattr(args, "session") and not args.session:
                args.session = [session]
            _start(args, command, screen)
        else:
            first.text = words
            _start(first, turn, screen)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    screen = Screen()
    if argv and argv[0] in ("help", "-h", "--help"):
        print(HELP, end="")
        return c.DONE
    if argv and argv[0] in ("version", "--version", "-V"):
        print(f"hyg {__version__}")
        return c.DONE
    try:
        name, args, command = read(argv)
        if name in (*_STARTS, "go"):
            piped = c.piped_in()
            if name in _STARTS and not args.text and not piped:
                if not sys.stdin.isatty() or args.json or args.detach:
                    raise HygProblem('Say what should be done: hyg "fix the failing test"')
                return talk(args, screen)
            args.text = c.with_piped(args.text, piped)
    except HygProblem as exc:
        screen.say(screen.bad("hyg: ") + str(exc))
        return 2
    except KeyboardInterrupt:
        return 130
    return _start(args, command, screen)


if __name__ == "__main__":
    # Whoever reads the output may stop early, as in `hyg ls | head`.
    try:
        code = main()
        sys.stdout.flush()
    except BrokenPipeError:
        with contextlib.suppress(OSError):
            sys.stderr.close()
        code = 141
    sys.exit(code)
