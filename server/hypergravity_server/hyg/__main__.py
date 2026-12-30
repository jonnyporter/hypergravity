"""`hyg`: reads the command line and starts what it asks for."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import difflib
import errno
import io
import os
import re
import shlex
import sys
from collections.abc import Callable, Sequence
from typing import cast

from .. import i18n, platform, words as texts
from ..platform.names import here
from . import commands as c
from . import computer, tools
from . import words as hyg_words
from .confirm import NotConfirmed
from .mac import HygProblem, Mac, preferred_language
from .screen import Keyboard, Screen

# words: draft
_LOAD_CONTEXT_HELP = "--context 64K, 1M, or auto sets conversation length"

# words: draft
def _finished_help() -> str:
    return i18n.t(
        "hyg.help.finished",
        """\
Finished work
  hyg check            run checks, --choose which ones, --list all
  hyg clash            show both sides where lines clash
  hyg fix              ask agent to fix failed checks or resolve a clash
  hyg land             run checks, merge into main, verify every added line
{land_extra}
  hyg clean-up         remove the copy once all lines are in main
  hyg project          show work not yet in main and any missing lines
{project_extra}
  hyg running          list programs running in your projects, --stop PORT
{extra}
  Commands exit 1 when something needs you, and accept --json.""",
        land_extra=hyg_words.HELP_WORKERS_LAND, project_extra=hyg_words.HELP_WITH_PROJECT,
        extra=hyg_words.HELP_EXT,
    )


# words: draft
def _help() -> str:
    template = here("""\
hyg, Hypergravity in Terminal

  hyg "fix the failing test"      start a new session in this folder
  hyg --no-project "a packing list as a table"
                                  work in a new folder in ~/Hypergravity
  hyg ask --no-project "why?"     ask a question that needs no files
  hyg quiet on|off               remember whether to hide routine steps
  hyg retitle [SESSION]           name the session from recent messages
  hyg snip [NAME] [--save TEXT]  list, read or save text
                       /snip NAME adds it to the next message
                       /quote TEXT quotes an answer in a session,
                       /unquote clears quotes
  hyg side "why this change?"     ask without adding to the session
  hyg ask "why is it slow?"       ask a question without changing files
  hyg plan "split the importer"   make a plan without changing files
  hyg                             start an interactive session
  hyg go "now the docs too"       continue the last session in this folder
{go_extra}
  git diff | hyg "review this"    include piped input with your message

Session options
  -a, --agent NAME     agent ID from hyg agents, or mac (model on this Mac)
  -m, --model NAME     choose a model, part of the name is enough
      --mode MODE      ask, plan, confirm, auto or bypass
  hyg mode MODE [SESSION]        change mode, type yes in Terminal for bypass
      --copy           work in a separate copy on a new Git branch
      --edits          edit files without asking, still ask before commands
      --speed fast     request Fast for this session, standard to turn off
      --effort LEVEL   how long to think, such as low, medium, or high
  -C, --folder PATH    run in another folder
  -d, --detach         start in the background and return immediately
      --thoughts       show thinking
      --json           print one event per line, for scripts

Sessions
  hyg ls                 list sessions, --here for this folder
                         {list_extra}
  {decisions_help}
  hyg pin [SESSION]      pin or unpin, --off
  hyg later [SESSION]    set aside, --until TIME, --off
  hyg archive [SESSION]  archive or restore, --undo
{link_help}
{computer_help}
  hyg watch              follow a running session
  hyg watch --all --json  stream session events without conversation text
                         --since NUMBER, --project FOLDER, --kind KIND
  hyg stop               stop the current run

Changes
  hyg new ADDRESS      fetch a project here, -C FOLDER to choose where
  hyg diff             uncommitted, --turn, --main or --commit ID, --names
  hyg project --repos  list repositories or choose them by relative path
  hyg incoming         count commits from main, --take to merge into the copy
  hyg land --undo      undo a local merge, --only-safe after a partial merge
  hyg check --repo ID  list or run checks for one repository
  hyg commit           -m "message", --push
  hyg push
  hyg merge            merge a copy back into its project
  hyg pr               open a pull request, --title, --body, --draft
  hyg pr --list        list open pull requests, --show for the current one
  hyg theme FILE       print VS Code colors, --use to apply, --reset to undo
  hyg views            --issues QUERY or --requests mine, review, or open
                       --filter WORDS, --forget, --open N, --page N, --json
  hyg issue [WORDS]    search issues in this project
  hyg why FILE:LINE    see where a line came from
  hyg land --all       merge ready sessions in order
                       --no-resolve to leave clashes
  hyg back             restore files before a message, --before ID or --undo
  /ref @name           in a session, find @items, #issues, /commands,
                       or $skills, then /ref NUMBER or /unref
{fork_help}

{finished}

{files}

{tools}

{widgets}

{preview}

{rules}

{terminal}

Places
  hyg places           list computers, -P NAME to inspect one
  hyg places pair      add a computer with its pairing link
  hyg places --ssh HOST    check and add a Mac or Linux computer
  hyg places --install NAME    install Hypergravity after confirmation
  hyg move PLACE       move a session, -s SESSION, --target-path PATH
  hyg move --fork      make a separate session here after an interrupted move
  hyg share            print a guest link once, --ttl day or week

{workers_help}

{night}

This Mac
  hyg doctor           check this Mac, --fix to repair what can be repaired
  hyg report           preview diagnostics, --save FILE to save after review
  hyg status           model, memory, relay, and running sessions
{updates}
  hyg agents           list available agents, sign-in NAME to sign in
                       install NAME, check NAME or update NAME
  hyg limits           used this week and reset time of every plan
  hyg mcp              connect external agents over MCP, --skill for guide
  hyg models           list models on this Mac
  hyg load NAME        {load_context}
  hyg unload
  hyg get [WORDS]      find models on huggingface.co, or download one by name
                       --helper NAME to speed up an installed model
  hyg downloads        show downloads, or pause, resume, or cancel
  hyg trash NAME       move a model to the Trash
  hyg pair             show QR code to pair your iPhone
  hyg open [FOLDER]    open Hypergravity
{moving_in}

Session commands use the last session here, or one named by title or ID from
hyg ls. Press Ctrl-C to stop a run, or twice to exit. If your message starts
like a command, run: hyg run "stop the timer when the page closes".
""")
    return i18n.t(
        "hyg.help", template,
        fork_help=i18n.t(
            "hyg.help.fork",
            "  hyg fork [SESSION]   list messages and forks, --at ID to fork after one\n"  # words: draft
            "  hyg rewind [SESSION] --before ID to go back, --files to restore edits too"  # words: draft
        ),
        updates=hyg_words.HELP_UPDATES,
        computer_help=i18n.t("hyg.help.computer", computer.HELP),
        finished=_finished_help(), load_context=i18n.t("hyg.help.context", _LOAD_CONTEXT_HELP), files=hyg_words.HELP_WITH_FILES,
        tools=i18n.t("hyg.help.tools", tools.HELP_WITH_TOOLS), widgets=hyg_words.HELP_WITH_WIDGETS, preview=hyg_words.HELP_PREVIEW,
        rules=hyg_words.HELP_WITH_RULES, night=hyg_words.HELP_WITH_NIGHT, list_extra=hyg_words.HELP_LIST_EXTRA,
        decisions_help=hyg_words.HELP_DECISIONS, link_help=hyg_words.HELP_LINK, moving_in=hyg_words.HELP_WITH_MOVING_IN,
        terminal=hyg_words.HELP_WITH_TERMINAL, workers_help=hyg_words.HELP_WITH_WORKERS, go_extra=hyg_words.HELP_WORKERS_GO,
    ) + "\n" + hyg_words.MORE_HELP + "\n" + hyg_words.SURE_HELP + "\n"


HELP = _help()


def _guide(args: list[str]) -> str:
    if not args:
        return i18n.t("hyg.help.first", """\
hyg, Hypergravity in Terminal

  hyg "fix the failing test"    start work in this folder
  hyg ask "how does it work?"   get an answer without changing files
  hyg plan "add a search box"   make a plan before changing files
  hyg ls                        see what needs you
  hyg go "add a test too"       continue the last session here
  hyg watch                     follow the current work
  hyg stop                      stop the current run
  hyg diff                      see what changed
  hyg check                     run the checks
  hyg agents                    see who can work here

Choose a mode with --mode ask, plan, confirm, auto or bypass.
Run hyg help all for every command or hyg help COMMAND for details.
""")  # words: draft
    if args == ["all"]:
        return _help()
    from .more import help_for
    details = help_for(args)
    return details + "\n" if details else _help()


# These take a message.
_STARTS = ("run", "ask", "plan")
_OTHER_NAMES = {"list": "ls", "sessions": "ls", "mac": "status", "checks": "check", "ps": "running"}
# These are commands alone or with the number of a session. With other words they begin a task: hyg fix the importer
_ALSO_TASKS = {"check", "fix"}
_IS_ID = re.compile(r"[0-9a-f]{4,32}")
_LOAD_OPTIONS = frozenset({"-C", "--folder", "--context", "--"})


def _join_context(args: list[str]) -> list[str]:
    """Keeps values like `-1M` attached to `--context` so argparse does not read them as flags."""
    joined: list[str] = []
    i = 0
    while i < len(args):
        if args[i] == "--":
            joined.extend(args[i:])
            break
        if args[i] in ("-C", "--folder") and i + 1 < len(args):
            joined.extend(args[i : i + 2])
            i += 2
            continue
        if (
            args[i] == "--context"
            and i + 1 < len(args)
            and args[i + 1] not in _LOAD_OPTIONS
            and not args[i + 1].startswith(("-C", "--folder=", "--context="))
        ):
            joined.append(f"--context={args[i + 1]}")
            i += 2
            continue
        joined.append(args[i])
        i += 1
    return joined


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        text = f"{message[0].upper()}{message[1:]}".rstrip(".")
        raise HygProblem(i18n.t("hyg.__main__.error", "{text}. All commands: hyg help.", text=text))


def _session_choices(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("words", nargs="*")
    parser.add_argument("-a", "--agent", type=c.agent_choice)
    parser.add_argument("-m", "--model")
    parser.add_argument("--mode", action=hyg_words.ModeChoice)
    parser.add_argument("--copy", action="store_true")
    parser.add_argument("--edits", action="store_true")
    parser.add_argument("--effort")
    parser.add_argument("--speed", choices=["fast", "standard"])
    parser.add_argument("-d", "--detach", action="store_true")
    parser.add_argument("--thoughts", action="store_true")
    parser.add_argument("--json", action="store_true")


Action = c.Command | Callable[[argparse.Namespace], int] | Callable[[argparse.Namespace, Screen], int]


async def _land(desk: c.Desk) -> int:
    from . import work, workers

    if getattr(desk.args, "group", False):
        if desk.args.all or desk.args.no_resolve or desk.args.undo:
            raise HygProblem(hyg_words.GROUP_LAND_USAGE)
        return await workers.land_group(desk)
    return await work.land(desk)


def _parsers(*, basic: bool = False) -> dict[str, tuple[argparse.ArgumentParser, Action]]:
    made: dict[str, tuple[argparse.ArgumentParser, Action]] = {}

    def add(name: str, command: Action, *, on_session: bool = False) -> argparse.ArgumentParser:
        parser = _Parser(prog=f"hyg {name}", add_help=False, allow_abbrev=False)
        parser.add_argument("-C", "--folder")
        if on_session:
            parser.add_argument("session", nargs="*")
        made[name] = (parser, command)
        return parser

    run = add("run", c.run)
    _session_choices(run)
    run.add_argument("--no-project", action="store_true")
    ls = add("ls", c.ls)
    ls.add_argument("--project", action="store_true")
    ls.add_argument("--search", nargs="+", metavar="WORDS")
    ls.add_argument("--later", action="store_true")
    ls.add_argument("--archived", action="store_true")
    ls.add_argument("--all", action="store_true")
    ls.add_argument("--here", action="store_true")
    ls.add_argument("--json", action="store_true")
    if basic:
        return made

    from . import actions, decisions, docs, files, imports, keys, link, mcp, move, night, places
    from . import asked as asked_cmd, doctor, preview, proof, rules, setup, share, space, terminal, week, widget, work, workers
    from . import limits

    for mode in _STARTS[1:]:
        parser = add(mode, c.run)
        _session_choices(parser)
        parser.set_defaults(mode=mode)
        parser.add_argument("--no-project", action="store_true")
    mode_parser = add("mode", c.change_mode)
    mode_parser.add_argument("mode", action=hyg_words.ModeChoice)
    mode_parser.add_argument("session", nargs="*")
    go = add("go", c.go)
    _session_choices(go)
    go.add_argument("-s", "--session", nargs=1)
    go.add_argument("--clean", action="store_true")
    add("decisions", decisions.decisions).add_argument("--json", action="store_true")
    add("pin", c.pin, on_session=True).add_argument("--off", action="store_true")
    later = add("later", c.later, on_session=True)
    later.add_argument("--until")
    later.add_argument("--off", action="store_true")
    add("archive", c.archive, on_session=True).add_argument("--undo", action="store_true")
    computer.add_parser(add("computer", computer.computer, on_session=True))
    watch = add("watch", c.watch, on_session=True)
    watch.add_argument("--all", action="store_true")
    watch.add_argument("--since", type=int)
    watch.add_argument("--kind")
    watch.add_argument("--project")
    watch.add_argument("--thoughts", action="store_true")
    watch.add_argument("--json", action="store_true")
    add("quiet", c.quiet).add_argument("setting", choices=["on", "off"])
    add("retitle", c.retitle, on_session=True)
    snip = add("snip", c.snip)
    snip.add_argument("name", nargs="?")
    snip.add_argument("--save")
    side = add("side", c.side)
    side.add_argument("question", nargs="+")
    side.add_argument("-s", "--session", nargs=1, default=[])
    add("stop", c.stop, on_session=True)
    new = add("new", c.new_project)
    new.add_argument("address")
    new.add_argument("--yes", action="store_true")
    diff = add("diff", c.diff, on_session=True)
    diff.add_argument("--names", action="store_true")
    which = diff.add_mutually_exclusive_group()
    which.add_argument("--turn", action="store_true")
    which.add_argument("--main", action="store_true")
    which.add_argument("--commit")
    commit = add("commit", c.commit, on_session=True)
    commit.add_argument("-m", "--message")
    commit.add_argument("--push", action="store_true")
    add("push", c.push, on_session=True)
    add("incoming", c.incoming, on_session=True).add_argument("--take", action="store_true")
    add("merge", c.merge, on_session=True)
    pr = add("pr", c.pr, on_session=True)
    pr.add_argument("--title")
    pr.add_argument("--body")
    pr.add_argument("--draft", action="store_true")
    pr.add_argument("--json", action="store_true")
    pr.add_argument("--list", choices=("mine", "review", "open"), nargs="?", const="open")
    pr.add_argument("--show", action="store_true")
    theme = add("theme", work.theme)
    theme.add_argument("file", nargs="?")
    action = theme.add_mutually_exclusive_group()
    action.add_argument("--use", action="store_true")
    action.add_argument("--reset", action="store_true")
    views = add("views", work.views)
    choice = views.add_mutually_exclusive_group()
    choice.add_argument("--issues")
    choice.add_argument("--requests", choices=("open", "review", "mine"))
    choice.add_argument("--open", type=int)
    views.add_argument("--filter")
    views.add_argument("--page", type=int)
    views.add_argument("--forget", action="store_true")
    views.add_argument("--json", action="store_true")
    issue = add("issue", work.issue)
    issue.add_argument("query", nargs="*")
    issue.add_argument("--state", choices=("open", "closed", "all"), default="open")
    issue.add_argument("--json", action="store_true")
    why = add("why", work.why)
    why.add_argument("location", metavar="FILE:LINE")
    why.add_argument("-s", "--session", nargs=1)
    why.add_argument("--json", action="store_true")
    back = add("back", c.back, on_session=True).add_mutually_exclusive_group()
    back.add_argument("--undo", action="store_true")
    back.add_argument("--before")
    fork = add("fork", c.fork, on_session=True)
    fork.add_argument("--at")
    fork.add_argument("--json", action="store_true")
    rewind = add("rewind", c.fork, on_session=True)
    rewind.add_argument("--before", required=True)
    rewind.add_argument("--files", action="store_true")
    rewind.add_argument("--json", action="store_true")
    check = add("check", work.check, on_session=True)
    check.add_argument("--list", action="store_true")
    check.add_argument("--choose", action="store_true")
    check.add_argument("--add", nargs=1)
    check.add_argument("--only", nargs=1)
    check.add_argument("--again", action="store_true")
    check.add_argument("--repo")
    land = add("land", _land, on_session=True)
    land.add_argument("-m", "--message")
    land.add_argument("--all", action="store_true")
    land.add_argument("--undo", action="store_true")
    land.add_argument("--only-safe", action="store_true")
    land.add_argument("--no-resolve", action="store_true")
    land.add_argument("--group", action="store_true")
    for name, command in (("fix", work.fix), ("clash", work.clash), ("clean-up", work.clean_up)):
        add(name, command, on_session=True)
    project = add("project", work.project)
    project.add_argument("where", nargs="*")
    position = project.add_mutually_exclusive_group()
    for flag in ("pin", "unpin", "archive", "unarchive"):
        position.add_argument("--" + flag, dest="position", action="store_const", const=flag)
    permissions = project.add_mutually_exclusive_group()
    permissions.add_argument("--allowed", action="store_true")
    permissions.add_argument("--revoke", metavar="COMMAND")
    project.add_argument("--all", action="store_true")
    project.add_argument("--repos", nargs="*", metavar="PATH")
    project.add_argument("--open", action="store_true")
    project.add_argument("--file", action="append", metavar="PATH")
    ignored = project.add_mutually_exclusive_group()
    ignored.add_argument("--keep-ignored", action="append", metavar="PATH")
    ignored.add_argument("--no-ignored", action="store_true")
    folders = project.add_mutually_exclusive_group()
    folders.add_argument("--copy-folder", action="append", metavar="PATH")
    folders.add_argument("--no-copy-folders", action="store_true")
    project.add_argument("--undo", action="store_true")
    running = add("running", work.running)
    running.add_argument("--stop", type=int, metavar="PORT")
    running.add_argument("--force", action="store_true")
    agreed = add("agreed", work.agreed, on_session=True)
    agreed.add_argument("--goal")
    agreed.add_argument("--decision", action="append", dest="decisions")
    agreed.add_argument("--boundary", action="append", dest="boundaries")
    agreed.add_argument("--clear-failed", dest="clear_failed")
    agreed.add_argument("--revision", type=int)
    review = add("review", work.review, on_session=True)
    review.add_argument("--run", action="store_true")
    asked = add("asked", asked_cmd.asked, on_session=True)
    asked.add_argument("--run", action="store_true")
    asked.add_argument("--finish", action="store_true")
    asked.add_argument("--fine", type=int, metavar="N")
    for name in ("check", "clash", "fix", "land", "clean-up", "project", "running", "agreed", "review", "asked"):
        made[name][0].add_argument("--json", action="store_true")
    add("status", c.status)
    agents = add("agents", c.agents)
    agents.add_argument("what", nargs="*")
    agents.add_argument("--code", action="store_true")
    add("models", c.models)
    limits.add_parser(add("limits", limits.limits))
    load = add("load", c.load)
    load.add_argument("name", nargs="+")
    # 0 is as much as there is room for.
    load.add_argument("--context", type=c.parse_context, default=0)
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

    class _EnvParser(_Parser):
        def error(self, message: str) -> None:  # type: ignore[override]
            raise HygProblem(hyg_words.ENV_USAGE)

        def parse_intermixed_args(
            self,
            args: Sequence[str] | None = None,
            namespace: argparse.Namespace | None = None,
        ) -> argparse.Namespace:
            files.check_env_argv(list(args or ()))
            parsed = super().parse_intermixed_args(args, namespace)
            files.check_env_argv(list(parsed.what), parsed=True)
            return parsed

    env_parser = _EnvParser(prog="hyg env", add_help=False, allow_abbrev=False)
    env_parser.add_argument("-C", "--folder")
    env_parser.add_argument("what", nargs="*")
    made["env"] = (env_parser, files.env)
    edit = add("edit", files.edit)
    edit.add_argument("files", nargs="+", metavar="FILE")
    tools_parser = add("tools", tools.tools)
    tools_parser.add_argument("what", nargs="*")
    tools_parser.add_argument("--json", action="store_true")
    tools_parser.add_argument("--name")
    tools_parser.add_argument("--transport", choices=("http", "stdio"))
    tools_parser.add_argument("--url")
    tools_parser.add_argument("--command")
    tools_parser.add_argument("--arg", action="append", dest="server_args")
    tools_parser.add_argument("--env-key", action="append", dest="env_keys")
    tools_parser.add_argument("--header", dest="header_name")
    tools_parser.add_argument("--auth", choices=("none", "oauth", "header", "env"))
    tools_parser.add_argument("--client-id", dest="client_id")
    tools_parser.add_argument("--scope", choices=("global", "project"))
    tools_parser.add_argument("--timeout", type=int)
    mcp_parser = _Parser(prog="hyg mcp", add_help=False, allow_abbrev=False)
    mcp_parser.add_argument("--skill", action="store_true")
    made["mcp"] = (mcp_parser, mcp.run)
    docs.add_parser(add)
    widget.add_parser(add("widget", widget.widget))
    link.add_parser(add("link", link.link))
    imports.add_parser(made, _Parser)
    keys.add_parser(made, _Parser)
    places.add_parser(add("places", places.places))
    move.add_parser(add("move", move.move))
    share.add_parser(add("share", share.share, on_session=True))
    preview.add_parser(add)
    proof.add_parser(add)
    rules.add_parser(made, _Parser)
    terminal.add_parser(add)
    actions.add_parser(add)
    setup.add_parser(add)
    add("doctor", doctor.doctor).add_argument("--fix", action="store_true")
    space.add_parser(add)
    report = add("report", work.report)
    report.add_argument("--save")
    workers.add_parsers(add)
    night.add_parser(made, _Parser)
    week.add_parser(made, _Parser)
    return made


def read(argv: list[str]) -> tuple[str, argparse.Namespace, Action]:
    """Keep --yes out of messages and arguments after a literal --."""
    end = argv.index("--") if "--" in argv else len(argv)
    yes = "--yes" in argv[:end]
    if yes:
        argv = [arg for arg in argv[:end] if arg != "--yes"] + argv[end:]
    name, args, command = _read(argv)
    if yes and name == "mode" and args.mode == "bypass":
        raise HygProblem(hyg_words.BYPASS_TERMINAL)
    if yes and (not argv or name in (*_STARTS, "go")):
        raise HygProblem(hyg_words.SURE_TERMINAL)
    args.yes = yes
    args.operation = name
    return name, args, command


def _read(argv: list[str]) -> tuple[str, argparse.Namespace, Action]:
    """The command, what was chosen, and what does it."""
    if argv and argv[0] not in (*_STARTS, "go", "ls") and not argv[0].startswith("-"):
        from .more import perform, read_action
        if chosen := read_action(argv):
            return chosen.route.name, chosen, perform
    if argv and argv[0] in ("-P", "--place"):
        if len(argv) < 2:
            raise HygProblem(i18n.t("hyg.__main__.read", "Name a computer after --place."))  # words: draft
        target = argv[2] if len(argv) > 2 else "places"
        if target not in ("places", "move"):
            raise HygProblem(i18n.t("hyg.__main__.read.1", "Use --place with places or move."))  # words: draft
        argv = [target, *argv[:2], *argv[3:]]
    if argv:
        argv = [_OTHER_NAMES.get(argv[0], argv[0]), *argv[1:]]
    basic = not argv or argv[0] in ("run", "ls") or argv[0].startswith("-")
    parsers = _parsers(basic=basic)
    if not basic:
        from . import widget, work, workers
    if len(argv) == 1 and argv[0].isalpha() and argv[0] not in parsers:
        # One word alone is more likely a slip than a task.
        if near := difflib.get_close_matches(argv[0], parsers, n=1, cutoff=0.7):
            raise HygProblem(i18n.t("hyg.__main__.read.2", "Unknown command {value1}. Did you mean hyg {value2}? To send it as a message: hyg run {value3}.", value1=argv[0], value2=near[0], value3=argv[0]))
    is_command = bool(argv) and argv[0] in parsers
    if is_command and argv[0] in _ALSO_TASKS and len(argv) > 1 and not (argv[1].startswith("-") or _IS_ID.fullmatch(argv[1])):
        is_command = False
    name = argv[0] if is_command else "run"
    rest = argv[1:] if is_command else argv
    if name == "load":
        rest = _join_context(rest)
    elif name == "tools":
        rest = tools.join_arg_values(rest)
    elif name == "widget":
        rest = widget.join_arg_values(rest)
    parser, command = parsers[name]
    args = parser.parse_intermixed_args(rest)
    if name == "project":
        work.check_project_args(args)
    elif name == "agreed":
        work.check_agreed_args(args)
    elif name == "tools":
        tools.check_tools_args(args)
    elif name in ("go", "land", "workers", "race", "split"):
        if name == "land" and (
            args.only_safe and not args.undo or args.undo and (args.all or args.group or args.message or args.no_resolve)
        ):
            raise HygProblem(hyg_words.GROUP_LAND_USAGE)
        workers.check_args(name, args)
    if name in (*_STARTS, "go"):
        args.text = " ".join(args.words).strip()
    return name, args, command


async def _do(args: argparse.Namespace, command: c.Command, screen: Screen) -> int:
    keyboard = Keyboard.find() if screen.err.isatty() else None
    try:
        if getattr(args, "mode", None) == "bypass" and (keyboard is None or not sys.stdin.isatty()):
            raise HygProblem(hyg_words.BYPASS_TERMINAL)
        from . import doctor, widget

        key = os.environ.get("HYPERGRAVITY_WIDGET_TOKEN")
        if key and command is widget.widget:
            port = os.environ.get("HYPERGRAVITY_WIDGET_PORT", "")
            if args.what[:1] != ["set"] or not re.fullmatch(r"[0-9]{1,5}", port) or not 0 < int(port) <= 65535:
                raise HygProblem(texts.WIDGET_BAD_FORM)
            client = Mac(f"http://127.0.0.1:{port}", key)
        elif command is doctor.doctor:
            client = await Mac.reach(start=args.fix, say=screen.status)
        else:
            client = await Mac.reach(say=screen.status)
        async with client as mac:
            screen.status(None)
            # Keep a script's refusal to one line, including commands with local previews.
            if keyboard or getattr(args, "yes", False) or getattr(args, "operation", "") in (
                *_STARTS, "go", "watch", "get", "agents", "terminal", "fix", "review", "asked", "ls",
            ):
                return await command(c.Desk(mac, screen, keyboard, args))
            notes = io.StringIO()
            try:
                return await command(c.Desk(mac, Screen(screen.out, notes), None, args))
            except NotConfirmed:
                notes.truncate(0)
                raise
            finally:
                screen.err.write(notes.getvalue())
    finally:
        screen.status(None)
        screen.end_answer()
        if keyboard is not None:
            keyboard.close()


def _start(args: argparse.Namespace, command: Action, screen: Screen) -> int:
    try:
        if command is c.ls or command is c.run:
            return asyncio.run(_do(args, cast(c.Command, command), screen))
        from . import files, keys, link, mcp, widget, work

        if command is work.theme:
            return work.print_theme(args, screen)
        if command is files.edit:
            asyncio.run(Mac.check_before_edit())
            return files.edit(args)
        if command is mcp.run:
            return mcp.run(args, screen)
        if command is work.project and args.open:
            asyncio.run(work.check_before_open())
            return work.open_project(args)
        if command is widget.widget:
            widget.check_args(args)
        elif command is link.link:
            link.check_args(args)
        if command is keys.keys:
            return asyncio.run(keys.start(args, screen))
        return asyncio.run(_do(args, cast(c.Command, command), screen))
    except NotConfirmed as exc:
        screen.say(screen.bad(i18n.t("hyg.__main__._start", "hyg: ")) + str(exc))
        return exc.status
    except HygProblem as exc:
        screen.say(screen.bad(i18n.t("hyg.__main__._start", "hyg: ")) + str(exc))
        return c.FAILED
    except KeyboardInterrupt:
        screen.say("")
        return 130


def _typed(prompt: str) -> str:
    if platform.IS_WINDOWS and sys.stdin.isatty():
        from .console import typed

        return typed(prompt)
    return input(prompt)


def _has_more() -> bool:
    if platform.IS_WINDOWS and sys.stdin.isatty():
        from .console import has_line

        return has_line(0.05)
    import select

    return bool(select.select([sys.stdin], [], [], 0.05)[0])


def _one_message() -> str:
    """What someone types, also when it is pasted and has several lines."""
    lines = [_typed("> ")]
    while True:
        more = []
        while _has_more():
            line = f"{_typed('')}\n" if platform.IS_WINDOWS and sys.stdin.isatty() else sys.stdin.readline()
            if not line:
                break
            more.append(line.rstrip("\n"))
        if more:
            # The last line of a paste has no return, so it still waits to be read.
            lines += [*more, _typed("")]
        elif lines[-1].endswith("\\"):
            lines[-1] = lines[-1][:-1]
            lines.append(_typed("  "))
        else:
            return "\n".join(lines)


def _review_paste(text: str, screen: Screen) -> str:
    """Keep the paste in memory, even while editing it in a terminal."""
    import uuid

    lines = text.split("\n")
    while True:
        choice = _typed(i18n.t("hyg.paste.ask", "Paste.txt [r] read, [e] edit line, [f] send as file, [t] send as text, Return cancels: ")).strip().lower()  # words: draft
        if choice == "r":
            for number, line in enumerate(lines, 1):
                screen.say(f"{number}  {hyg_words.plain(line, strict=True)}")
        elif choice == "e":
            raw = _typed(i18n.t("hyg.paste.line", "Line number: "))  # words: draft
            if raw.isdecimal() and len(raw) <= 9 and 1 <= int(raw) <= len(lines):
                lines[int(raw) - 1] = _typed("> ")
        elif choice in ("f", "t"):
            content = "\n".join(lines)
            if choice == "t":
                return content
            key = str(uuid.uuid4()).upper()
            return f"~~~Paste-{key}.txt\n{content}\n~~~End-{key}"
        elif not choice:
            return ""


def talk(first: argparse.Namespace, screen: Screen) -> int:
    """A conversation: one message after the other in the same session."""
    try:
        import readline
    except ImportError:
        readline = None
        if platform.IS_WINDOWS:
            from . import console as readline  # It keeps what was sent, with the same words.
    else:
        readline.set_auto_history(False)
        readline.clear_history()

    screen.say(screen.dim(i18n.t("hyg.__main__.talk", "Type a message. /help for commands, /new for a new session, Ctrl-D to exit.")))
    session: str | None = None
    parsers = None
    quotes: list[str] = []
    refs: list[tuple[str, str]] = []
    selected: list[str] = []
    workers: dict[int, dict[str, str]] = {}
    worker: dict[str, str] | None = None

    async def reference(desk: c.Desk) -> int:
        from .references import choices

        refs.clear()
        workers.clear()
        if rest and (session or rest[0].startswith("@")):
            refs.extend(await choices(desk, session or "", rest[0], list(parsers or {}), workers))
        for index, (label, value) in enumerate(refs, start=1):
            screen.say(f"{index}  {label}  {value}")
        if not refs:
            screen.say(i18n.t("hyg.ref.none", "No matches in this session"))  # words: draft
        return c.DONE

    async def quote(desk: c.Desk) -> int:
        if session and rest:
            detail = await desk.mac.get(f"/api/sessions/{session}")
            for message in reversed(detail["messages"]):
                if message["role"] == "assistant" and rest[0] in message["content"]:
                    lines = "\n".join("> " + line for line in rest[0].split("\n"))
                    quotes.append(f"> [message {message['id']}]\n{lines}")
                    screen.say(hyg_words.plain(quotes[-1]))
                    return c.DONE
        screen.say(i18n.t("hyg.quote.choose", "Choose words from an answer in this session."))  # words: draft
        return c.FAILED

    async def turn(desk: c.Desk) -> int:
        nonlocal session, worker
        if session is None:
            session = (await c.begin(desk))["id"]
        result = await c.follow(desk, {"id": session}, desk.args.text, worker=worker)
        worker = None
        return result

    while True:
        sys.stderr.write("\n")
        sys.stderr.flush()
        try:
            words = _one_message()
            pasted = words.count("\n") >= 200 or len(words.encode()) > 20 * 1024
            words = _review_paste(words, screen) if pasted else words.strip()
        except EOFError:
            screen.say("")
            return c.DONE
        except KeyboardInterrupt:
            continue
        name, *rest = words[1:].split(maxsplit=1) if not pasted and words.startswith("/") and len(words) > 1 else [""]
        if not words:
            continue
        if name and parsers is None:
            parsers = _parsers()
        if name in ("quit", "exit"):
            return c.DONE
        if name == "help":
            screen.say(_guide(rest[0].split() if rest else []))
        elif name == "snip" and rest and not rest[0].startswith("-") and len(rest[0].split()) == 1:
            async def insert(desk: c.Desk) -> int:
                items = await desk.mac.get("/api/snippets")
                if rest[0] not in items:
                    raise HygProblem(texts.NOT_OFFERED)
                selected.append(items[rest[0]])
                screen.say(c.plain(items[rest[0]], strict=True))
                return c.DONE
            _start(first, insert, screen)
        elif name == "ref":
            if rest and rest[0].isascii() and rest[0].isdigit() and len(rest[0]) < 6 and 0 < int(rest[0]) <= len(refs):
                index = int(rest[0]) - 1
                label, value = refs[index]
                if chosen := workers.get(index):
                    screen.say(f"{label} · {value}")
                    worker = {key: chosen[key] for key in ("agent_id", "model_id", "effort") if key in chosen}
                else:
                    screen.say(value)
                    selected.append(value)
            else:
                _start(first, reference, screen)
        elif name == "unref":
            selected.clear()
            worker = None
            refs.clear()
        elif name == "quote":
            _start(first, quote, screen)
        elif name == "unquote":
            quotes.clear()
        elif name == "new":
            quotes.clear()
            selected.clear()
            worker = None
            refs.clear()
            session = None
            if readline:
                readline.clear_history()
            screen.say(screen.dim(i18n.t("hyg.__main__.talk.1", "The next message starts a new session.")))
        elif parsers and name in parsers and name not in (*_STARTS, "go"):
            from . import mcp

            try:
                _, args, command = read([name, *shlex.split(rest[0] if rest else "")])
            except (HygProblem, ValueError) as exc:
                screen.say(str(exc))
                continue
            if command is mcp.run and not args.skill:
                # words: draft
                screen.say(i18n.t("hyg.__main__.talk.2", "Run hyg mcp from an MCP client, not inside an interactive session. For setup steps: /mcp --skill."))
                continue
            if (
                session
                and hasattr(args, "session")
                and not (name == "archive" and args.undo)
                and not (name == "land" and args.group)
            ):
                if isinstance(args.session, list) and not args.session:
                    args.session = [session]
                elif name == "actions" and args.session is None and args.what and args.what[0] == "run":
                    args.session = session
            _start(args, command, screen)
        else:
            first.text = "\n\n".join([*quotes, *selected, words])
            if _start(first, turn, screen) == c.DONE:
                if readline:
                    readline.add_history(first.text)
                quotes.clear()
                selected.clear()
                refs.clear()


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    with i18n.locale("en" if "--json" in argv else preferred_language()):
        return _main(argv)


def _main(argv: list[str]) -> int:
    screen = Screen()
    if argv and argv[0] in ("help", "-h", "--help"):
        print(_guide(argv[1:]), end="")
        return c.DONE
    if argv and argv[0] in ("version", "--version", "-V"):
        from . import updates
        print(updates.version())
        return c.DONE
    if argv and argv[0] == "update":
        if len(argv) != 1:
            screen.say("Run hyg update without options in Terminal.")  # words: draft
            return 2
        from . import updates
        return asyncio.run(updates.ask(screen))
    try:
        name, args, command = read(argv)
        if getattr(args, "mode", None) == "bypass" and not sys.stdin.isatty():
            raise HygProblem(hyg_words.BYPASS_TERMINAL)
        if name in (*_STARTS, "go") and not (name == "go" and getattr(args, "clean", False)):
            piped = c.piped_in()
            if name in _STARTS and not args.text and not piped:
                if not sys.stdin.isatty() or args.json or args.detach:
                    raise HygProblem(i18n.t("hyg.__main__._main", "Include a message: hyg \"fix the failing test\"."))
                return talk(args, screen)
            args.text = c.with_piped(args.text, piped)
    except HygProblem as exc:
        screen.say(screen.bad(i18n.t("hyg.__main__._main.1", "hyg: ")) + str(exc))
        return 2
    except KeyboardInterrupt:
        return 130
    return _start(args, command, screen)


if __name__ == "__main__":
    if platform.IS_WINDOWS:
        from .console import prepare

        prepare()
    # Whoever reads the output may stop early, as in `hyg ls | head`.
    try:
        code = main()
        sys.stdout.flush()
    except OSError as problem:
        # Windows calls a pipe that nobody reads an invalid argument.
        if not (isinstance(problem, BrokenPipeError) or platform.IS_WINDOWS and problem.errno == errno.EINVAL):
            raise
        with contextlib.suppress(OSError):
            sys.stderr.close()
        code = 141
    sys.exit(code)
