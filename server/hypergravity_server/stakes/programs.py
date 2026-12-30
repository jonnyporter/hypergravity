"""What programs do with their arguments: what the shell has itself, what starts another program, and the many that only read,
write or delete files. Git, the tools of a project and small scripts have modules of their own."""

from __future__ import annotations

import base64
import os
import re
import shutil
import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from . import texts
from .files import NAMES, NUMBER, UNKNOWN, Arg, Files, is_whole, on_disk
from .places import fold, is_shown, runs_when_opened
from .options import Given, spec, split
from .shell import Text, Unclear

if TYPE_CHECKING:
    from .walk import State, Vars, Walk

# Where the Mac, Homebrew, Xcode and the managers of languages keep their programs.
_TOOL_FOLDERS = re.compile(
    r"/(?:usr/)?s?bin|/usr/libexec|/usr/local/s?bin|/opt/homebrew/s?bin|/(?:opt/homebrew|usr/local)/(?:opt|Cellar)/[^/]+/(?:[^/]+/)*s?bin|"
    r"/Applications/Xcode[^/]*\.app/Contents/Developer/(?:usr|Toolchains/[^/]+/usr)/bin|/Library/Developer/CommandLineTools/usr/bin|"
    r"/usr/local/go/bin|/Library/Frameworks/Python\.framework/Versions/[^/]+/bin|/Applications/Docker\.app/Contents/Resources/bin|"
    r"~/(?:\.cargo|\.local|go|\.bun|\.deno|\.volta|\.swiftly|\.docker|\.orbstack|\.rd|\.foundry|\.dotnet/tools|\.fzf|\.rbenv|\.pyenv)/bin|"
    r"~/(?:\.asdf|\.rbenv|\.pyenv|\.local/share/mise)/shims|~/\.nvm/versions/node/[^/]+/bin|~/Library/pnpm|~/\.local/share/(?:uv|mise|fnm)/.+/bin"
)
_PROJECT_FOLDERS = re.compile(r".*/(?:node_modules/\.bin|\.?venv[^/]*/bin|env/bin|vendor/bin|\.bundle/bin|\.swiftpm/bin)")
if os.name == "nt":
    _TOOL_FOLDERS = re.compile(
        _TOOL_FOLDERS.pattern + r"|/mingw64/bin|[a-z]:/windows(?:/system32(?:/(?:openssh|windowspowershell/v1\.0))?)?|"
        r"[a-z]:/program files(?: \(x86\))?/(?:git/(?:cmd|(?:usr/|mingw64/)?bin)|nodejs|powershell/\d+|dotnet|go/bin|docker/docker/resources/bin|github cli|cmake/bin)|"
        r"~/appdata/(?:local/(?:programs/(?:git/(?:cmd|(?:usr/|mingw64/)?bin)|python/[^/]+(?:/scripts)?)|microsoft/windowsapps|pnpm)|roaming/npm)|~/scoop/shims", re.I
    )
    _PROJECT_FOLDERS = re.compile(_PROJECT_FOLDERS.pattern + r"|.*/(?:\.?venv[^/]*|env)/scripts", re.I)


def is_tool_folder(folder: str, files: Files) -> bool:
    folder = os.path.normpath(folder).replace(os.sep, "/")
    home = files.home.as_posix()
    named = "~" + folder[len(home) :] if folder.startswith(home + "/") else folder
    return bool(_TOOL_FOLDERS.fullmatch(named)) or bool(_PROJECT_FOLDERS.fullmatch(folder))


@dataclass
class Call:
    """One program with its arguments, and all that surrounds it."""

    walk: Walk
    name: str
    args: list[Arg]
    state: State
    given: Arg  # what it can read from the one before
    where: str
    env: Vars
    is_project: bool = False  # comes from the project's own folder for tools

    def fact(self, kind: str, name: str = "", more: str = "") -> None:
        self.walk.effects.add(kind, name, self.where, more)

    def read(self, *files: Arg) -> None:
        for file in files:
            self.walk.files.read(file, self.state.folder, self.where)

    def write(self, *files: Arg, adds: bool = False, edits: bool = False) -> None:
        for file in files:
            self.walk.files.write(file, self.state.folder, self.where, adds=adds, edits=edits)

    def split(self, text: str, *, is_long: bool = False, stops: bool = False) -> Given:
        """The arguments by a description. Files that options name are read or written right away."""
        given = split(self.args, spec(text, is_long), self.walk.files, self.state.folder, stops=stops)
        for name, value in given.options:
            kind = given.kinds.get(name, "")
            if value is not None and kind in ("<", ">"):
                (self.read if kind == "<" else self.write)(value)
            elif value is not None and kind == "@":
                self.must_be_near(value)
        return given

    def must_be_near(self, folder: Arg) -> None:
        """A folder that a tool works in: only one of the project, or for things that are thrown away."""
        if folder.made:
            return
        if not folder.known and folder.safe != "name":
            raise Unclear("unknown_value", folder)
        path = self.walk.files.at(folder, self.state.folder)
        if not self.walk.files.is_inside(path) and not self.walk.files.is_temp(path):
            raise Unclear("unknown_option", folder)

    def text_of(self, file: Arg, most: int = 65_536) -> str:
        """The contents of a file that says what happens. It has to be the same later on."""
        if not file.known or file.glob:
            raise Unclear("unknown_value", file)
        files = self.walk.files
        path = files.at(file, self.state.folder)
        if files.changed.covers(path):
            raise Unclear("changed_before", file)
        try:
            if not path.exists():
                raise Unclear("missing", file)
            if not path.is_file() or path.stat().st_size > most:
                raise Unclear("unreadable", file)
            if files.is_other:
                self.fact("runs_project", file, "other commit")
            return path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as error:
            raise Unclear("unreadable", file) from error

    def again(self, words: list[Arg], given: Arg | None = None) -> Arg:
        """Another program that this one starts."""
        if not words:
            return Arg("")
        return self.walk.call(words, self.state, self.given if given is None else given, self.where)

    def names(self) -> Arg:
        """Names of files here as output. None of them can be taken for an option, unless one begins like that."""
        files, folder = self.walk.files, self.state.folder
        try:
            is_odd = folder is None or any(name.startswith("-") for name in os.listdir(folder)) or files.git.has_odd_names()
        except OSError:
            is_odd = True
        return UNKNOWN if is_odd else NAMES


def start(walk: Walk, words: list[Arg], state: State, given: Arg, where: str, env: Vars) -> Arg:
    call = Call(walk, str(words[0]), words[1:], state, given, where, env)
    if call.name in _SHELL:
        return _SHELL[call.name](call) or Arg("")
    _find(call)
    if call.name in _ALSO_PROGRAMS and not call.is_project:  # /bin/echo
        return _SHELL[call.name](call) or Arg("")
    if len(call.args) == 1 and call.args[0].known and call.args[0] in ("--version", "--help", "-version") and call.name not in ("env", "xargs") and "/" not in call.name:
        if call.is_project:
            call.fact("runs_project", call.name)
        return UNKNOWN
    from . import git, tools

    for programs in (_SPECIAL, git.PROGRAMS, tools.PROGRAMS):
        if call.name in programs:
            printed = programs[call.name](call)
            return UNKNOWN if printed is None else printed
    if call.name in _TABLE:
        return _by_table(call, *_TABLE[call.name])
    printed = tools.other(call)
    return UNKNOWN if printed is None else printed


def _find(call: Call) -> None:
    """Which program a name leads to: one of the Mac, one of the project, or a file that somebody wrote."""
    files, name = call.walk.files, call.name
    if os.name == "nt":  # It finds a program by its name alone, and by its whole one.
        name = call.name = name.replace("\\", "/")
        if "/" not in name:
            name = call.name = re.sub(r"\.(?:exe|cmd)$", "", name, flags=re.I)
    if "/" not in name:
        for folder in call.state.paths:
            if os.path.lexists(os.path.join(folder, name)):
                call.is_project = bool(_PROJECT_FOLDERS.fullmatch(os.path.normpath(folder).replace(os.sep, "/")))
                break
        return
    if name.startswith("/dev/"):
        raise Unclear("unseen_code", name)
    path = os.path.normpath(os.path.join(call.state.folder or "/nowhere", on_disk(name) if re.match("/[a-zA-Z]/", name) else name))
    folder, base = os.path.split(path.replace(os.sep, "/"))
    if is_tool_folder(folder, files):
        if files.changed.covers(Path(path)):
            raise Unclear("changed_before", name)
        if os.name == "nt":
            base = re.sub(r"\.(?:exe|cmd)$", "", base, flags=re.I)
        call.name, call.is_project = base, bool(_PROJECT_FOLDERS.fullmatch(folder))
    # Everything else keeps its path as its name, and tools.other() looks into it.


# What the shell does itself


def _cd(call: Call) -> None:
    given, state, files = call.split("-LPqse"), call.state, call.walk.files
    target = given.rest[0] if given.rest else Arg(files.home.as_posix())
    if target.known:
        target = Arg(on_disk(target), glob=target.glob, made=target.made)
    if len(given.rest) > 1 or not target.known or target.glob or target == "-" or state.folder is None and not is_whole(target):
        if target.made and not target.known:
            state.folder = files.temps[-1] / "made-by-this-command"
            files.made.add(state.folder)
            return
        state.folder = None
        return
    # A shell takes .. as a step back in the name, a program as the folder above. Where a link lies between, they part.
    path = Path(os.path.normpath(os.path.join(state.folder or "/", target or ".")))
    if os.path.realpath(path) != os.path.realpath(os.path.join(state.folder or "/", target or ".")):
        raise Unclear("unknown_folder", target)
    files.at(target or ".", state.folder)  # Not through a link that this command itself has made.
    state.folder = path if path.is_dir() and path not in files.changed or path in files.made else None


def _echo(call: Call) -> Arg:
    args = call.args[1:] if call.args and call.args[0] in ("-n", "-e", "-E", "-ne") else call.args
    if all(arg.known and not arg.glob for arg in args):
        text = " ".join(args) + ("" if len(args) < len(call.args) and "n" in call.args[0] else "\n")
        return Arg(text) if "\\" not in text else UNKNOWN
    if len(args) == 1 and args[0].glob:
        return call.names()
    return Arg("", False, many=True, safe=args[0].safe if len(args) == 1 and args[0] == "" else "")


def _printf(call: Call) -> Arg:
    args = call.args
    if args and args[0].startswith("-v"):  # It sets a variable, also PATH.
        raise Unclear("unknown_option", "-v")
    if len(args) == 1 and args[0].known and "%" not in args[0]:
        return Arg(args[0].replace("\\n", "\n")) if "\\" not in args[0].replace("\\n", "") else UNKNOWN
    if len(args) > 1 and args[0] in ("%s", "%s\\n", "%s\n") and all(arg.known for arg in args[1:]):
        return Arg("".join(arg + ("\n" if len(args[0]) > 2 else "") for arg in args[1:]))
    if len(args) == 2 and args[0] in ("%s", "%s\\n", "%s\n"):
        return Arg("", False, many=True, safe=args[1].safe if args[1] == "" else "")
    return UNKNOWN


def _print(call: Call) -> Arg:
    given = call.split("-rlnRN -u=")
    return _echo(replace(call, args=given.rest))


def _declare(call: Call) -> None:
    given = call.split("-gxraAlupfFi --")
    for arg in given.rest:
        name, has_value, _ = arg.partition("=")
        if not arg.known and not has_value or not re.fullmatch(r"\w+", name):
            raise Unclear("unknown_value", arg)
        if has_value:
            value = arg.rest(len(name) + 1)
            if given.has("-i") and not (value.isdigit() or value.safe == "number"):
                raise Unclear("unknown_value", arg)
            call.walk._set(name, value, call.state, call.where)
        elif call.name != "export" and call.name != "readonly":
            call.walk._set(name, Arg("") if not given.has("-a", "-A") else [], call.state, call.where)


def _unset(call: Call) -> None:
    for arg in call.args:
        if not arg.known or arg in ("PATH", "HOME", "IFS"):
            raise Unclear("variable", arg)
        call.state.vars.pop(arg, None)
        if call.args[0] == "-f":
            call.state.functions.pop(arg, None)


_KNOWN_MODES = {"pipefail", "errexit", "nounset", "xtrace", "noglob", "verbose", "errtrace", "nullglob", "failglob", "globstar",
                "nonomatch", "no_nomatch", "err_exit", "no_unset", "null_glob", "pipe_fail", "allexport", "monitor", "nomatch"}  # fmt: skip


def _set(call: Call) -> None:
    args, index = call.args, 0
    while index < len(args):
        arg = args[index]
        index += 1
        if not arg.known and not arg.safe:
            raise Unclear("unknown_value", arg)
        if arg == "--" or not arg.startswith(("-", "+")):
            call.state.args = args[index:] if arg == "--" else args[index - 1 :]
            return
        if not re.fullmatch(r"[-+][aeuxvEhmo]+", arg):
            raise Unclear("unknown_option", arg)
        if "o" in arg:
            if index >= len(args) or args[index].lower() not in _KNOWN_MODES:
                raise Unclear("unknown_option", args[index] if index < len(args) else arg)
            index += 1


def _modes(call: Call) -> None:
    for arg in call.args:
        if not arg.known or arg not in ("-s", "-u", "-q") and arg.lower() not in _KNOWN_MODES:
            raise Unclear("unknown_option", arg)


def _read(call: Call) -> None:
    given = call.split("-rseqA -a= -p= -d= -n= -N= -t? -u= -k?")
    for name in [*given.rest, *given.values("-a")] or [Arg("REPLY")]:
        if not name.known or not re.fullmatch(r"\w+(?:\?.*)?", name, re.S):
            raise Unclear("unknown_value", name)
        call.walk._set(name.split("?")[0], Arg("", False, safe=call.given.safe if len(given.rest) < 2 else ""), call.state, call.where)


def _eval(call: Call) -> Arg:
    if not all(arg.known for arg in call.args):
        raise Unclear("unseen_code", call.where)
    return call.walk.read_script(" ".join(call.args), call.state, call.given)


_HOME_SCRIPTS = re.compile(r"\.(?:cargo/env|nvm/nvm\.sh|sdkman/bin/sdkman-init\.sh|asdf/asdf\.sh|bashrc|zshrc|zprofile|profile|bash_profile|local/bin/env)")


def _source(call: Call) -> Arg | None:
    if not call.args:
        return None
    file, *args = call.args
    if not file.known:
        raise Unclear("unknown_value", file)
    path = call.walk.files.at(file, call.state.folder)
    if path.name == "activate" and _PROJECT_FOLDERS.fullmatch(path.parent.as_posix()) and path.parent not in call.walk.files.changed:
        call.state.paths.insert(0, str(path.parent))
        call.state.vars["VIRTUAL_ENV"] = Arg(str(path.parent.parent))
        call.fact("runs_project", file)
        return None
    if call.walk.files.home in path.parents and _HOME_SCRIPTS.fullmatch(path.relative_to(call.walk.files.home).as_posix()):
        return None  # The person's own, it runs whenever they open a window.
    if args:
        raise Unclear("not_understood", call.where)
    call.read(file)
    return call.walk.read_script(call.text_of(file), call.state, call.given)


def _over(call: Call) -> Arg:
    call.state.is_over = True
    return Arg("")


def _trap(call: Call) -> None:
    if call.args and call.args[0].known and call.args[0] not in ("-", "", "-l"):
        call.walk.read_script(call.args[0], call.state.copy(), UNKNOWN)
    elif call.args and not call.args[0].known:
        raise Unclear("unknown_value", call.where)


def _exec(call: Call) -> Arg:
    given = call.split("-cl -a=", stops=True)
    printed = call.again(given.rest)
    call.state.is_over = bool(given.rest)
    return printed


def _command(call: Call) -> Arg:
    given = call.split("-pvV", stops=True)
    if given.has("-v", "-V"):
        return _where(replace(call, args=given.rest))
    hidden = call.state.functions
    call.state.functions = {}
    try:
        return call.again(given.rest)
    finally:
        call.state.functions = hidden


def _where(call: Call) -> Arg:
    """which, type and command -v: the path of a program."""
    names = [arg for arg in call.args if not arg.startswith("-")]
    path = shutil.which(names[0]) if len(names) == 1 and names[0].known and not call.state.paths else None
    return Arg(path + "\n") if path and is_tool_folder(os.path.dirname(path), call.walk.files) else UNKNOWN


def _test(call: Call) -> None:
    call.walk._compares(call.args)


def _let(call: Call) -> None:
    for arg in call.args:
        if not arg.known:
            raise Unclear("unknown_value", arg)
        call.walk._sum([Text(arg, True)], call.state)


def _shift(call: Call) -> None:
    count = int(call.args[0]) if call.args and call.args[0].isdigit() else 1
    if not any(arg.many for arg in call.state.args):
        call.state.args = call.state.args[count:]


def _nothing(call: Call) -> Arg:
    return Arg("")


def _kill(call: Call) -> None:
    """Only what this command itself has started is its own. A number below zero means many at once."""
    args = call.args[1:] if call.args and re.fullmatch(r"-(?:[A-Za-z]\w*|\d+)", call.args[0]) and call.args[0].known else call.args
    if call.args[:1] and call.args[0] in ("-l", "-0"):
        return
    if not args:
        call.fact("stops", "?")
    for arg in args:
        if not (arg.known and re.fullmatch(r"%[1-9]\d{0,3}", arg) and int(arg[1:]) <= call.state.jobs or arg.made):
            call.fact("stops", arg or "?")
            return


_SHELL: dict[str, Callable[[Call], Arg | None]] = {
    "cd": _cd, "chdir": _cd, "echo": _echo, "printf": _printf, "print": _print, "export": _declare, "declare": _declare,
    "typeset": _declare, "local": _declare, "readonly": _declare, "integer": _declare, "unset": _unset, "set": _set, "setopt": _modes,
    "unsetopt": _modes, "shopt": _modes, "read": _read, "eval": _eval, "source": _source, ".": _source, "exit": _over, "return": _over,
    "break": _over, "continue": _over, "logout": _over, "trap": _trap, "exec": _exec, "command": _command, "builtin": _command,
    "noglob": _command, "type": _where, "which": _where, "whence": _where, "where": _where, "test": _test, "[": _test, "let": _let,
    "shift": _shift, ":": _nothing, "true": _nothing, "false": _nothing, "wait": _nothing, "jobs": _nothing, "bg": _nothing,
    "fg": _nothing, "times": _nothing, "umask": _nothing, "ulimit": _nothing, "rehash": _nothing, "sleep": _nothing, "kill": _kill,
    "pwd": lambda call: Arg(f"{call.state.folder.as_posix()}\n") if call.state.folder and not call.args else UNKNOWN,
}  # fmt: skip


_ALSO_PROGRAMS = {"echo", "printf", "true", "false", "test", "[", "pwd", "sleep", "kill", "which"}


# Programs that start others


def _behind(options: str, skips: int = 0) -> Callable[[Call], Arg]:
    """A program that starts what stands behind its own options."""

    def run(call: Call) -> Arg:
        return call.again(call.split(options, stops=True).rest[skips:])

    return run


def _env(call: Call) -> Arg:
    words = call.split("-i -u= -0 --ignore-environment --unset= --null", stops=True).rest
    env: Vars = {}
    while words and re.match(r"\w+=", words[0]):
        name, _, _ = words[0].partition("=")
        env[name] = words.pop(0).rest(len(name) + 1)
        call.walk.check(name, env[name], call.state, call.where)
    if not words:
        return UNKNOWN
    if not words[0].known:
        raise Unclear("unknown_value", call.where)
    return call.again(words)


def _xargs(call: Call) -> Arg:
    given = call.split("-0rtpx -n= -P= -I= -L= -s= -E= -J= -R= -d= -a< --null --no-run-if-empty --max-args= --max-procs= --delimiter= --arg-file< "
                       "--verbose --max-lines? --replace? --exit", stops=True)  # fmt: skip
    words = given.rest or [Arg("echo")]
    value = Arg("", False, many=True, safe=call.given.safe)
    if call.given.known and not given.has("-0", "--null", "-a", "--arg-file"):  # What comes in is known, so these are its words.
        if re.search(r"[\"'\\]", call.given):
            raise Unclear("not_understood", call.where)
        values = [Arg(word) for word in call.given.split()]
    else:
        values = [value]
    if mark := given.value("-I", "-J", "--replace") or (Arg("{}") if given.has("--replace") else None):
        if not mark.known:
            raise Unclear("unknown_value", call.where)
        for one in values[:20]:
            call.again([_put(word, mark, one) for word in words], UNKNOWN)
        if len(values) > 20:
            raise Unclear("too_long")
        return UNKNOWN
    return call.again([*words, *values], UNKNOWN)


def _put(word: Arg, mark: str, value: Arg) -> Arg:
    """A word with something put in the place of {}."""
    if mark not in word:
        return word
    if value.known and word.known:
        return Arg(word.replace(mark, value))
    before, _, behind = word.partition(mark)
    return Arg(before + value, False, many=False, safe=value.safe if ".." not in behind else "")


def _find_files(call: Call) -> Arg:
    """find: where it looks, which files it takes, and what it does with them."""
    args = call.args
    index = 0
    while index < len(args) and args[index].known and re.fullmatch(r"-[EHLPXdsx]+", args[index]):
        index += 1
    starts = []
    while index < len(args) and not args[index].startswith(("-", "(", "!")):
        if args[index].may_be_option:
            raise Unclear("unknown_value", args[index])
        starts.append(args[index])
        index += 1
    for one in starts:
        call.read(one)
    names, is_plain = [], True
    found = call.names() if all(one.safe or one.known and call.walk.files.is_inside(call.walk.files.at(one, call.state.folder)) for one in starts) else UNKNOWN
    lead = starts[0] if len(starts) == 1 and starts[0].known else Arg("." if not starts else "")
    found = Arg(lead + "/" if lead else "", False, many=True, safe=found.safe)
    while index < len(args):
        arg = args[index]
        index += 1
        if not arg.known:
            raise Unclear("unknown_value", arg)
        if arg in ("-exec", "-execdir", "-ok", "-okdir"):
            end = next((i for i in range(index, len(args)) if args[i] == ";" or args[i] == "+" and args[i - 1] == "{}"), None)
            if end is None:
                raise Unclear("not_understood", call.where)
            each = Arg(found, False, many=args[end] == "+", safe=found.safe)
            words = [_put(word, "{}", each) for word in args[index:end]]
            if words and words[0] in ("rm", "rmdir", "unlink") and is_plain and names and all(map(_is_made_name, names)):
                pass  # find . -name '*.pyc' -exec rm {} +
            else:
                call.again(words, UNKNOWN)
            index = end + 1
        elif arg == "-delete":
            is_kept = is_plain and bool(names) and all(map(_is_made_name, names)) and bool(found.safe)
            call.walk.effects.add("deletes", " ".join(names) or lead or ".", call.where, is_kept=is_kept, is_outside=not found.safe)
        elif arg in ("-fprint", "-fprint0", "-fls", "-fprintf"):
            call.write(args[index])
            index += 1 + (arg == "-fprintf")
        elif arg in ("-name", "-iname") and index < len(args):
            names.append(args[index])
            index += 1
        elif arg in ("-o", "-or", "-a", "-and", "(", ")", "!", "-not", ","):
            is_plain = is_plain and arg not in ("!", "-not")
        elif arg == "-f":
            raise Unclear("unknown_option", arg)
    return found


def _is_made_name(name: str) -> bool:
    return bool(re.fullmatch(r"\*\.py[co]|__pycache__|\.DS_Store|\*\.o|\*\.log|\*\.tsbuildinfo|node_modules|\.pytest_cache|\*\.egg-info|\.mypy_cache|\.ruff_cache|\*\.d", name))


def _fd(call: Call) -> Arg:
    marks = ("-x", "-X", "--exec", "--exec-batch")
    at = next((i for i, arg in enumerate(call.args) if arg in marks), len(call.args))
    given = replace(call, args=call.args[:at]).split("* -e= -t= -d= -E= -g -c= -S= -o= -j= --extension= --type= --max-depth= --exclude= --color= "
                                                     "--changed-within= --changed-before= --size= --owner= --base-directory= --search-path= -x! -X! --exec! --exec-batch!")  # fmt: skip
    call.read(*given.rest[1:])
    inside = all(arg.known and call.walk.files.is_inside(call.walk.files.at(arg, call.state.folder)) for arg in given.rest[1:])
    found = call.names() if inside else UNKNOWN
    if words := call.args[at + 1 :]:
        words = words[: next((i for i, arg in enumerate(words) if arg == ";"), len(words))]
        each = Arg("", False, many=call.args[at] in ("-X", "--exec-batch"), safe=found.safe)
        marked = [word for word in words if re.search(r"\{(?:/|//|\.|/\.)?\}", word)]
        words = [Arg(re.split(r"\{(?:/|//|\.|/\.)?\}", word)[0], False, safe=found.safe) if word in marked else word for word in words]
        call.again(words if marked else [*words, each], UNKNOWN)
    return found


def _other_shell(call: Call) -> Arg:
    given = call.split("-celuxifns -o= --norc --noprofile --login --posix", stops=True)
    kind = "zsh" if call.name == "zsh" else "bash"
    if any(mode not in _KNOWN_MODES for mode in given.values("-o")):
        raise Unclear("unknown_option", "-o")
    from .walk import State

    inner = State(call.state.folder, paths=list(call.state.paths), inside=(*call.state.inside, "sh"))
    if len(inner.inside) > 6:
        raise Unclear("too_long")
    if given.has("-n") and not given.has("-c"):
        call.read(*given.rest)
        return UNKNOWN
    if given.has("-c"):
        if not given.rest or not given.rest[0].known:
            raise Unclear("unseen_code", call.where)
        inner.args = given.rest[2:]
        inner.vars["0"] = given.rest[1] if len(given.rest) > 1 and not given.rest[1].many else UNKNOWN if given.rest[1:] else Arg("/bin/" + kind)
        return call.walk.read_script(given.rest[0], inner, call.given, kind)
    if given.rest and not given.has("-s"):
        inner.args, inner.vars["0"] = given.rest[1:], given.rest[0]
        call.read(given.rest[0])
        return call.walk.read_script(call.text_of(given.rest[0]), inner, call.given, kind)
    if not call.given.known:
        raise Unclear("unseen_code", call.where)
    return call.walk.read_script(call.given, inner, UNKNOWN, kind)


def _sudo(call: Call) -> Arg:
    call.fact("gives_access", call.name, "root")
    return call.again(call.split("-EHnkS -u= -g=", stops=True).rest)


def _powershell(call: Call) -> Arg:
    """PowerShell and cmd. What they are told is put into the words of sh first."""
    from .powershell import translated
    from .walk import State

    args, is_cmd, text = list(call.args), call.name == "cmd", None
    while args and args[0].known and re.match(r"-|//?\w", args[0]):
        option = args.pop(0).lstrip("-/").lower()
        if is_cmd and option in ("c", "k") or not is_cmd and option and "command".startswith(option):
            text = " ".join(args)
            break
        if not is_cmd and option and ("encodedcommand".startswith(option) or option in ("ec", "enc")) and args and args[0].known:
            try:
                text = base64.b64decode(args[0], validate=True).decode("utf-16-le")
            except ValueError:
                raise Unclear("unseen_code", call.where) from None
            break
        if not is_cmd and option == "file" and args:
            text = call.text_of(args[0])
            break
        if not is_cmd and re.match(r"(?:ex|ep|o|in|w|v|conf|cus|set)", option) and args:  # They have a value, such as Bypass.
            args.pop(0)
    if text is None and args and not is_cmd:  # What stands there alone is a command as well.
        text = " ".join(args)
    if not all(arg.known for arg in args) or text is None and not call.given.known or text == "-":
        raise Unclear("unseen_code", call.where)
    inner = State(call.state.folder, paths=list(call.state.paths), inside=(*call.state.inside, "sh"))
    if len(inner.inside) > 6:
        raise Unclear("too_long")
    return call.walk.read_script(translated(call.given if text is None else text, is_cmd=is_cmd), inner, call.given, "bash")


# Programs that change files


def _copy(call: Call) -> None:
    """cp, mv and install: from many places into one."""
    given = call.split("-RraAfivnpPLHcXxNhsSTubdDCMU -m= -o= -g= -t> --recursive --archive --force --verbose --no-clobber --preserve? --update? --no-dereference "
                       "--interactive --parents --reflink? --mode= --no-target-directory")  # fmt: skip
    files, folder, moves = call.walk.files, call.state.folder, call.name == "mv"
    *sources, target = given.rest or [Arg("")]
    if call.name == "install" and given.has("-d"):
        for one in given.rest:
            files.make_folder(one, folder, call.where)
        return
    if not sources or given.has("-t"):
        raise Unclear("not_understood", call.where)
    sources = [one for source in sources for one in files.each(source, folder)]
    if not target.known and not target.made:
        raise Unclear("unknown_value", target)
    place = files.at(target, folder) if not target.made else files.temps[-1] / "made"
    into = target.endswith("/") or place.is_dir() or len(sources) > 1 or target.made
    for source in sources:
        if not source.known and source.safe != "name" and not source.made:
            raise Unclear("unknown_value", source)
        end = Arg(os.path.join(target, os.path.basename(source.rstrip("/")))) if into and source.known and not target.made else target
        if moves:
            if not source.known:
                raise Unclear("unknown_value", source)
            is_safe_move = files.is_inside(files.at(target, folder)) if not target.made else False
            files.delete(source, folder, call.where, moves=is_safe_move or files.is_temp(files.at(source, folder)))
        else:
            call.read(source)
        if not source.known and not target.made:  # Which names it has is not known, but they are names from here.
            files.write(Arg(target.rstrip("/") + "/", False, safe="name"), folder, call.where)
            files.redirect(place)
            continue
        real = None if source.made or not source.known else files.at(os.path.dirname(source.rstrip("/")) or ".", folder) / os.path.basename(source.rstrip("/"))
        is_folder = real is not None and real.is_dir() and not real.is_symlink()
        if is_folder and into and not moves and not target.made and files.at(end, folder).is_dir():
            files.write(end, folder, call.where)  # It goes into a folder that is there, and may write over what is in it.
            if files.is_lost(files.at(end, folder)):
                call.walk.effects.add("replaces", end, call.where)
        else:
            files.write(end, folder, call.where, adds=given.has("-n", "--no-clobber"))
        if real is None or is_folder or real.is_symlink():
            files.redirect(files.at(end, folder) if not target.made else place)


def _link(call: Call) -> None:
    given = call.split("-sfnhivFTL --symbolic --force --no-dereference --verbose")
    if len(given.rest) not in (1, 2):
        raise Unclear("not_understood", call.where)
    target, name = given.rest[0], given.rest[1] if len(given.rest) == 2 else Arg(os.path.basename(given.rest[0]))
    if not target.known or not name.known:
        raise Unclear("unknown_value", call.where)
    files = call.walk.files
    place = files.at(name, call.state.folder)
    if place.is_dir() and not given.has("-n", "-h", "-T"):
        name = Arg(os.path.join(name, os.path.basename(target)))
    if not given.has("-s", "--symbolic"):
        call.must_be_near(target)  # A second name for the same file. Whoever writes to one changes the other.
    call.write(name)
    entry = files.at(os.path.dirname(name) or ".", call.state.folder) / os.path.basename(name)
    files.changed.add(entry)
    files.links[fold(entry.as_posix())] = entry, str(target) if given.has("-s", "--symbolic") else str(files.at(target, call.state.folder))


def _remove(call: Call) -> None:
    given = call.split("-rRfivdIPWx --recursive --force --verbose --dir --interactive? --one-file-system")
    for one in given.rest:
        files = call.walk.files
        if given.has("-r", "-R", "--recursive") and one.known:
            path = files.at(one, call.state.folder)
            if files.is_inside(path) and path.is_dir() and not files._is_made(path) and path not in files.made:
                call.fact("deletes", one)
        call.walk.files.delete(one, call.state.folder, call.where)


def _make_folder(call: Call) -> None:
    for one in call.split("-pv -m= --parents --verbose --mode=").rest:
        call.walk.files.make_folder(one, call.state.folder, call.where)


def _touch(call: Call) -> None:
    call.write(*call.split("-acfhm -d= -r< -t= -A= --date= --reference< --no-create").rest, adds=True)


def _tee(call: Call) -> Arg:
    given = call.split("-aip --append --ignore-interrupts --output-error?")
    call.write(*given.rest, adds=given.has("-a", "--append"))
    return call.given


def _change_mode(call: Call) -> None:
    mode, *files = call.split("-RvhfPHLc --recursive --verbose --changes").rest or [Arg("")]
    if call.name == "chmod" and not re.fullmatch(r"[0-7]{3,4}|[ugoa]*[-+=][rwxX]*(?:,[ugoa]*[-+=][rwxX]*)*", mode) or call.name != "chmod":
        raise Unclear("unknown_option", mode)
    call.write(*files, edits=True)


def _temp(call: Call) -> Arg:
    given = call.split("-dqu -t= -p@ --directory --quiet --tmpdir? --suffix=")
    for one in given.rest:
        if not re.search(r"XXX", one) or "/" in one and not call.walk.files.is_temp(call.walk.files.at(os.path.dirname(one), call.state.folder)):
            raise Unclear("unknown_option", one)
    return Arg("", False, made=True) if not given.has("-u") else UNKNOWN


def _tar(call: Call) -> None:
    args = call.args
    if args and args[0].known and re.fullmatch(r"[a-zA-Z]+", args[0]):  # tar xzf is tar -xzf
        args = [Arg("-" + args[0]), *args[1:]]
    given = replace(call, args=args).split("-cxtruzjJvOpkmhanS -f= -C@ -b= -X< -T< --create --extract --list --get --gzip --xz --bzip2 --zstd --verbose --file= --directory@ "
                                           "--exclude= --exclude-from< --strip-components= --keep-old-files --to-stdout --no-same-owner --no-xattrs --no-mac-metadata "
                                           "--wildcards --auto-compress --format= --transform!")  # fmt: skip
    archive = given.value("-f", "--file")
    if archive is not None and (not archive.known or re.match(r"[^/]*:", archive)):
        raise Unclear("unknown_value", archive)
    if given.has("-c", "--create", "-r", "-u"):
        if archive is not None and archive != "-":
            call.write(archive, adds=given.has("-r", "-u"))
        call.read(*[one for one in given.rest if not one.startswith("@")])
    elif given.has("-x", "--extract", "--get") and not given.has("-O", "--to-stdout"):
        if archive is not None:
            call.read(archive)
        _unpack(call, given.value("-C", "--directory"))
    elif archive is not None:
        call.read(archive)


def _unpack(call: Call, folder: Arg | None) -> None:
    """What is in an archive is not known. Only in a folder that is new or empty nothing can be lost."""
    files = call.walk.files
    target = folder if folder is not None else Arg(".")
    if target.made:
        return
    path = files.at(target, call.state.folder)
    call.walk.effects.add("writes", target, call.where, "temp" if files.is_temp(path) else "", is_outside=not files.is_inside(path))
    if path.is_dir() and any(path.iterdir()):
        call.walk.effects.add("replaces", target, call.where, "unpacked")
    files.redirect(path)


def _zip(call: Call) -> None:
    given = call.split("-rqjyXvouFD0123456789 -x= -i= --exclude= --recurse-paths --quiet")
    if given.rest:
        call.write(given.rest[0], adds=True)
        call.read(*given.rest[1:])


def _unzip(call: Call) -> None:
    given = call.split("-ltvpqonjaZz1 -d@ -x= -P=")
    call.read(*given.rest[:1])
    if not given.has("-l", "-t", "-v", "-p", "-Z", "-z"):
        _unpack(call, given.value("-d"))


def _press(call: Call) -> None:
    """gzip and the like put another file in the place of the one they are given."""
    given = call.split("-cdkftlvqnN123456789T0r -S= --stdout --decompress --keep --force --test --list --best --fast --rm!")
    if given.has("-c", "-t", "-l", "--stdout", "--test", "--list") or not given.rest or call.name.endswith("cat"):
        call.read(*given.rest)
        return
    for one in given.rest:
        call.write(Arg(one + ".gz") if one.known and not one.endswith((".gz", ".bz2", ".xz", ".zst")) else Arg(os.path.splitext(one)[0], one.known, safe=one.safe))
        if not given.has("-k", "--keep"):
            call.walk.files.delete(one, call.state.folder, call.where, moves=True)


def _rsync(call: Call) -> None:
    given = call.split("-avrznhutpgoDlLHAXcqPW --archive --verbose --recursive --dry-run --delete --delete-after --delete-excluded --exclude= --include= "
                       "--exclude-from< --include-from< --progress --stats --human-readable --compress --checksum --update --ignore-existing --partial "
                       "--info= --numeric-ids --links --copy-links --itemize-changes -i --size-only --no-perms --no-owner --no-group --mkpath")  # fmt: skip
    *sources, target = given.rest or [Arg("")]
    for one in given.rest:
        if not one.known and not one.safe:
            raise Unclear("unknown_value", one)
        if re.match(r"[^/]*:", one):
            call.fact("sends", one.split(":")[0].split("@")[-1] or one.split("/")[2], "files")
            return
    call.read(*sources)
    if given.has("-n", "--dry-run"):
        return
    path = call.walk.files.at(target, call.state.folder)
    call.write(target, adds=path.is_dir() or given.has("--ignore-existing"))
    if path.is_dir() and call.walk.files.is_lost(path) and not given.has("--ignore-existing"):
        call.walk.effects.add("deletes" if given.has("--delete", "--delete-after", "--delete-excluded") else "replaces", target, call.where)
    call.walk.files.redirect(path)


# Programs that go to the net


def _curl(call: Call) -> None:
    given = call.split(
        "-sSLfvikgG#N046IjJORZ -m= -A= -e= -H= -X= -r= -w= -b= -u= -o> -D> -c> -d= -F= -T= --silent --show-error --location --fail --verbose --include --insecure --head "
        "--compressed --globoff --get --no-buffer --http1.1 --http2 --http3 --ipv4 --ipv6 --fail-with-body --no-progress-meter --progress-bar --remote-name "
        "--remote-header-name --create-dirs --parallel --max-time= --connect-timeout= --retry= --retry-delay= --retry-max-time= --retry-all-errors --retry-connrefused "
        "--max-redirs= --max-filesize= --limit-rate= --user-agent= --referer= --header= --request= --range= --write-out= --cookie= --user= --output> --dump-header> "
        "--cookie-jar> --output-dir@ --url= --data= --data-raw= --data-binary= --data-urlencode= --data-ascii= --json= --form= --form-string= --upload-file= --url-query= "
        "--tlsv1.2 --tlsv1.3 --ssl-reqd --location-trusted")  # fmt: skip
    addresses = [*given.rest, *given.values("--url")]
    method = given.value("-X", "--request")
    data = ("-d", "-F", "-T", "--data", "--data-raw", "--data-binary", "--data-urlencode", "--data-ascii", "--json", "--form", "--form-string", "--upload-file", "--url-query")
    if any("%output" in value or value.startswith("@") for value in given.values("-w", "--write-out", "-H", "--header")):
        raise Unclear("unknown_option", call.where)
    if given.has("-O", "--remote-name"):
        for one in addresses:
            call.write(Arg(one.split("?")[0].rstrip("/").split("/")[-1] or "index", one.known))
    is_reading = not given.has(*data) and (method is None or method.upper() in ("GET", "HEAD", "OPTIONS"))
    _visit(call, addresses, is_reading, "data" if given.has(*data) else "address")


def _wget(call: Call) -> None:
    given = call.split("-qSOcnNv -O> -P@ -T= -t= -U= --quiet --output-document> --timeout= --tries= --user-agent= --no-verbose --show-progress --continue --spider "
                       "--server-response --max-redirect= --no-check-certificate --header=")  # fmt: skip
    if not given.has("-O", "--output-document", "--spider"):
        for one in given.rest:
            call.write(Arg(one.split("?")[0].rstrip("/").split("/")[-1] or "index.html", one.known))
    _visit(call, given.rest, True, "address")


def _visit(call: Call, addresses: list[Arg], is_reading: bool, what: str) -> None:
    for one in addresses or [Arg("")]:
        address = re.match(r"(?:(\w[\w+.-]*)://)?(?:[^/?#@]*@)?(\[[^\]]*\]|[^/?#:\s\\]*)(?::\d+)?(?=[/?#]|$)", one)
        if not address or not one.known and address.end() == len(one) and not one.endswith("/"):
            call.fact("sends", "", what)  # Not even who gets it is known.
            continue
        if (address[1] or "http").lower() not in ("http", "https"):
            raise Unclear("unknown_option", one)
        host = address[2].lower()
        is_here = bool(re.fullmatch(r"localhost|127(?:\.\d+){3}|\[::1\]|0\.0\.0\.0|[\w-]+\.localhost", host)) and "@" not in one and "\\" not in one
        call.fact("fetches" if is_here and is_reading else "sends", host, what)


def _sends(what: str) -> Callable[[Call], None]:
    def run(call: Call) -> None:
        names = [arg for arg in call.args if not arg.startswith("-")]
        host = next((n for n in names if "@" in n or ":" in n), names[0] if names else Arg(""))
        call.fact("sends", re.sub(r"^.*://|^[^@/]*@|:.*$", "", host), what)

    return run


# Settings of the Mac


def _only(reads: str, kind: str = "changes_setting") -> Callable[[Call], None]:
    """A program whose first word decides: these only read, all others change something."""
    allowed = re.compile(reads)

    def run(call: Call) -> None:
        first = call.args[0] if call.args else Arg("")
        if not first.known or not allowed.fullmatch(first):
            call.fact(kind, f"{call.name} {first}")

    return run


def _plutil(call: Call) -> None:
    given = split(call.args, spec("-p -lint -s -r -n -convert= -extract! -o> -e= -type! -replace! -insert! -remove! -create!", True), call.walk.files, call.state.folder)
    target = given.value("-o")
    call.read(*given.rest)
    if given.has("-convert") and target is None:
        call.write(*given.rest)
    elif target is not None and target != "-":
        call.write(target)


def _date(call: Call) -> Arg:
    given = call.split("-uRjn -r= -v= -d= -f= -I? --date= --utc --iso-8601? --rfc-3339= --reference<")
    if any(not one.startswith("+") for one in given.rest) and not given.has("-j"):
        raise Unclear("unknown_option", call.where)
    text = "".join(given.rest)
    return NUMBER if re.fullmatch(r"\+(?:%[sYmdHMSjN])+", text) else Arg("", False, safe="name")


def _count(call: Call) -> Arg:
    _by_table(call, *_TABLE[call.name])
    if call.name == "wc" and sum(arg in ("-l", "-c", "-w", "-m") for arg in call.args) == 1 and not call.split("-lcwmL").rest:
        return NUMBER
    return UNKNOWN


def _sysctl(call: Call) -> Arg:
    given = call.split("-aneqbhNodx")
    if any("=" in one for one in given.rest):
        call.fact("changes_setting", call.where)
    return NUMBER if given.rest and all(re.fullmatch(r"hw\.\w*(?:cpu|size)\w*", one) for one in given.rest) else UNKNOWN


def _processes(call: Call) -> Arg:
    if call.name == "ps" and any(arg == "-E" or not arg.startswith("-") and re.fullmatch(r"[a-zA-Z]*e[a-zA-Z]*", arg) for arg in call.args[:1]):
        call.fact("gives_access", "ps", "secret")  # shows what other programs were given in secret
    return NUMBER if call.name == "pgrep" or call.name == "lsof" and any(re.match(r"-\w*t", arg) for arg in call.args) else UNKNOWN


def _search(call: Call) -> Arg:
    """grep and rg."""
    if call.name == "rg":
        given = call.split("* -e= -f< -g= -t= -T= -A= -B= -C= -m= -r= -j= -d= -M= -E= --regexp= --file< --glob= --iglob= --type= --type-not= --context= --after-context= "
                           "--before-context= --max-count= --max-depth= --replace= --sort= --sortr= --color= --colors= --threads= --max-columns= --encoding= --engine= "
                           "--type-add= --ignore-file< --pre! --pre-glob= --hostname-bin! --hyperlink-format= --max-filesize= --field-match-separator=")  # fmt: skip
    else:
        given = call.split("* -e= -f< -A= -B= -C= -m= --regexp= --file< --include= --exclude= --exclude-dir= --exclude-from< --max-count= --context= --color?")
    files = given.rest if given.has("-e", "-f", "--regexp", "--file") or call.args[:1] == ["--files"] else given.rest[1:]
    call.read(*files)
    for one in files:  # Everything below the home folder: that is where keys and letters are.
        if one.known and not one.glob and (call.name == "rg" or given.has("-r", "-R", "--recursive", "--dereference-recursive")):
            path, home = call.walk.files.at(one, call.state.folder), call.walk.files.home
            if path == home or path in home.parents or path in (home / "Library", home / ".config"):
                call.fact("gives_access", one, "secret")
    if given.has("-c", "--count") and len(files) < 2 and not given.has("-r", "-R") and call.name != "rg":
        return NUMBER
    if given.has("-l", "--files-with-matches", "--files", "-L", "--files-without-match"):
        inside = all(one.known and not one.glob and call.walk.files.is_inside(call.walk.files.at(one, call.state.folder)) or one.safe for one in files)
        return call.names() if inside else UNKNOWN
    return call.given if not files and call.given.safe else UNKNOWN


def _filter(call: Call) -> Arg:
    """What goes through is the same kind of thing as before."""
    _by_table(call, *_TABLE[call.name])
    return Arg("", False, many=True, safe=call.given.safe) if call.given.safe or call.given.known and not call.given else UNKNOWN


def _name(call: Call) -> Arg:
    """basename and dirname"""
    given = call.split("-azs= --suffix= --multiple --zero") if call.name == "basename" else call.split("-z --zero")
    if len(given.rest) in (1, 2) and all(one.known for one in given.rest) and not given.options:
        text = given.rest[0].rstrip("/")
        text = os.path.basename(text) if call.name == "basename" else os.path.dirname(text) or ("/" if text.startswith("/") else ".")
        return Arg(text.removesuffix(given.rest[1]) if len(given.rest) == 2 and call.name == "basename" else text)
    return Arg("", False, safe=given.rest[0].safe if given.rest else "")


def _list_files(call: Call) -> Arg:
    given = call.split("* -I= -w= -T= --ignore= --hide= --width= --sort= --time= --color?")
    call.read(*given.rest)
    inside = all(one.known and call.walk.files.is_inside(call.walk.files.at(one.split("*")[0] or ".", call.state.folder)) or one.safe for one in given.rest)
    return call.names() if inside and not given.has("-l", "-a", "-A") else UNKNOWN


_SPECIAL: dict[str, Callable[[Call], Arg | None]] = {
    "open": lambda call: _open(call), "less": lambda call: _pager(call), "more": lambda call: _pager(call),
    "env": _env, "nohup": _behind(""), "nice": _behind("-n= --adjustment="), "time": _behind("-plv"), "stdbuf": _behind("-i= -o= -e="),
    "timeout": _behind("-k= -s= -v --foreground --preserve-status --kill-after= --signal=", 1), "taskpolicy": _behind("-bB -d= -g= -c= -t= -l="), "caffeinate": _behind("-disum -t= -w="),
    "arch": _behind("-arm64 -x86_64 -arm64e", 0), "command": _command, "xargs": _xargs, "find": _find_files, "fd": _fd, "sudo": _sudo, "doas": _sudo,
    "sh": _other_shell, "bash": _other_shell, "zsh": _other_shell, "dash": _other_shell,
    "cp": _copy, "mv": _copy, "install": _copy, "ln": _link, "rm": _remove, "rmdir": _remove, "unlink": _remove, "mkdir": _make_folder, "touch": _touch,
    "tee": _tee, "chmod": _change_mode, "chown": _change_mode, "mktemp": _temp, "tar": _tar, "zip": _zip, "unzip": _unzip, "rsync": _rsync,
    "gzip": _press, "gunzip": _press, "bzip2": _press, "xz": _press, "zstd": _press, "zcat": _press, "gzcat": _press,
    "curl": _curl, "wget": _wget, "ssh": _sends("command"), "scp": _sends("files"), "sftp": _sends("files"), "nc": _sends("data"), "ncat": _sends("data"),
    "telnet": _sends("data"), "ftp": _sends("files"), "dig": _sends("name"), "host": _sends("name"), "nslookup": _sends("name"), "ping": _sends("name"),
    "mail": _sends("mail"), "sendmail": _sends("mail"), "gist": _sends("files"), "traceroute": _sends("name"),
    "defaults": _only("read|read-type|domains|find|help"), "launchctl": _only("list|print|blame|dumpstate|help|print-disabled|managername"),
    "scutil": _only("--get|--dns|--proxy|--nwi|-r"), "pmset": _only("-g"), "csrutil": _only("status"), "spctl": _only("--status|-a|--assess"),
    "networksetup": _only("-(?:get|list|print)\\w*"), "softwareupdate": _only("-l|--list|--history"), "diskutil": _only("list|info|activity"),
    "tmutil": _only("status|destinationinfo|latestbackup|listbackups|listlocalsnapshots|version"), "crontab": _only("-l"), "hdiutil": _only("info|imageinfo|verify"),
    "xattr": _only("-l|-p|[^-].*"), "xcode-select": _only("-p|--print-path|-v"), "codesign": _only("-d\\w*|-v+|--verify|--display|-dv+"),
    "pkgutil": _only("--pkgs|--pkg-info|--files|--file-info|--check-signature"), "profiles": _only("status|list|show"), "log": _only("show|stats|help"),
    "zmodload": _only("zsh/(?:datetime|mathfunc|stat)"), "plutil": _plutil, "date": _date, "wc": _count, "sysctl": _sysctl, "ps": _processes, "pgrep": _processes, "lsof": _processes,
    "grep": _search, "egrep": _search, "fgrep": _search, "zgrep": _search, "ggrep": _search, "rg": _search, "ls": _list_files, "gls": _list_files,
    "basename": _name, "dirname": _name, "sed": texts.sed, "gsed": texts.sed, "awk": texts.awk, "gawk": texts.awk, "nawk": texts.awk, "mawk": texts.awk,
    "sqlite3": texts.sqlite, "pkill": _kill, "killall": _kill,
    "pbpaste": lambda call: call.fact("gives_access", "clipboard", "secret"), "pbcopy": lambda call: call.fact("replaces", "clipboard"),
    **dict.fromkeys(("head", "tail", "sort", "uniq", "tac", "rev"), _filter),
}  # fmt: skip


def _change_windows(call: Call) -> None:
    call.fact("changes_setting", call.args[0] if call.args else call.name)


# What changes the computer itself, where that is no Mac. The programs that a Mac has too are in the list before.
ELSEWHERE: dict[str, Callable[[Call], Arg | None]] = {
    "win32": {
        "powershell": _powershell, "pwsh": _powershell, "cmd": _powershell, "change-windows": _change_windows, "clip": lambda call: call.fact("replaces", "clipboard"),
        "taskkill": lambda call: call.fact("stops", next((arg for arg in call.args if not arg.startswith("/")), "?")), "reg": _only("query|compare|//?\\?", "changes_setting"),
        "schtasks": _only("//?(?:query|\\?)"), "sc": _only("query|queryex|qc"), "net": _only("view|statistics|help"), "netsh": lambda call: None if "show" in call.args else _change_windows(call),
        "winget": _only("list|search|show|--version|--info|source"), "choco": _only("list|search|info|outdated"), "scoop": _only("list|search|info|status"),
        "powercfg": _only("[/-]{1,2}(?:l|list|q|query|a|getactivescheme|batteryreport|sleepstudy)"), "icacls": _only("(?!)"),
        **dict.fromkeys("setx regedit regsvr32 bcdedit takeown attrib cipher diskpart format chkdsk vssadmin dism sfc msiexec shutdown wmic".split(), _only("(?!)")),
    },
    "linux": {
        "systemctl": _only("(?:--user|status|show|cat|list-\\S+|is-\\S+|--version)"), "gsettings": _only("get|list-\\S+|range|describe"), "dconf": _only("read|list|dump"),
        "loginctl": _only("list-\\S+|show-\\S+|\\S+-status"), "nmcli": _only("(?!)"), "flatpak": _only("list|info|search|remotes|history"), "snap": _only("list|info|find|version"),
        **dict.fromkeys("apt apt-get dnf yum pacman zypper apk".split(), _only("list|search|show|info|policy|-Q\\w*|-Ss|--version")),
        **dict.fromkeys("ufw iptables nft mount umount mkfs fdisk parted useradd usermod userdel update-alternatives shutdown reboot hostnamectl timedatectl".split(), _only("(?!)")),
    },
}.get(sys.platform, {})  # fmt: skip
_SPECIAL.update(ELSEWHERE)

# Programs that need no more than a description: their options, and what they do with the files they are given.
_LINES = """
cat tac nl rev wc fold fmt expand unexpand column comm join cmp od hexdump strings md5 shasum sha1sum sha256sum sha512sum md5sum cksum
    sum stat gstat du gdu df readlink realpath cut paste which whereis otool dwarfdump tokei scc mdls colrm look
    shellcheck hadolint yamllint actionlint markdownlint ditaa eza exa zipinfo rustfilt cat-file | * | read
head tail | * -n= -c= --lines= --bytes= | read
tr seq jot factor numfmt nproc cal ncal uptime sw_vers locale getconf vm_stat groups users who w id whoami uname tty printenv tput
    hostinfo machine system_profiler ioreg mdfind yes clear c++filt man apropos whatis info expr bc hostname | * -P! -C! -H! --pager! --html! | text
sort gsort | * -o> --output> --compress-program! -T@ --temporary-directory@ --files0-from< -k= -t= -S= --key= --field-separator= --buffer-size= | read
uniq | * -f= -s= -w= | read write
nm | * --plugin! | read
file | * -C! --compile! -m< -f< | read
objdump llvm-objdump jdeps javap size atos dyld_info vtool llvm-cov llvm-dwarfdump swift-demangle | * -o! -output! --output! -dotoutput! --dot-output! --output-dir! -output-dir! --generate-module-info! --generate-open-module! -cp= -classpath= --class-path= | read
less more | -RSFXNirEnm | read
diff gdiff | * -I= -x= -X< -U= -C= -W= -F= --label= --exclude= --color? --to-file< --from-file< | read
sdiff | * -o! --output! | read
tree | * -o> -R! -L= -I= -P= --filelimit= --gitignore | read
base64 | -dDnh -i< -o> -b= -w= --decode --input< --output> --break= --wrap= | read
xxd | -rpubieaE -l= -s= -c= -g= -n= -o= | read write
jq | * -f< --from-file< -L@ --indent= | text read
yq | * -i~ --inplace~ --in-place~ -s! --split-exp! --split-exp-file! -o= -p= --indent= --front-matter= --output-format= --input-format= | text read
cloc | --json --yaml --csv --md --quiet --by-file --by-file-by-lang --exclude-dir= --include-lang= --exclude-lang= --not-match-f= --not-match-d= --match-f= --out> --git --skip-uniqueness | read
shfmt | * -w~ --write~ | read
xmllint | --noout --format --nonet --html --huge --recover --xpath= --pretty= --schema< --output> --c14n | read
hexyl bat batcat | -pnAlr= --plain --number --line-range= --language= -l= --style= --color= --paging= --theme= --decorations= | read
dot | -T= -o> -K= -G= -N= -E= -v | read
pandoc | -f= -t= -r= -w= -o> -s --from= --to= --read= --write= --output> --standalone --toc --number-sections --wrap= --columns= --metadata= -M= -V= --variable= --mathjax | read
ffprobe | * -o! -report! | read
security | | none
""".strip()  # fmt: skip


def _table() -> dict[str, tuple[str, str]]:
    found = {}
    for line in re.split(r"\n(?!\s)", _LINES):
        names, options, rest = (part.strip() for part in line.split("|"))
        found.update(dict.fromkeys(names.split(), (" ".join(options.split()), rest)))
    return found


_TABLE = _table()


_VIEWERS = re.compile(r"(?:Preview|TextEdit|Finder|Xcode|Simulator|Safari|Google Chrome|Firefox|Arc|Visual Studio Code|Cursor|Zed|QuickTime Player|Numbers|Pages|Keynote|Console|Activity Monitor|Instruments)(?:\.app)?", re.I)


def _open(call: Call) -> None:
    """Opens a file, a folder or an address in an app. A page can hold code, and an app can do anything with what it is given."""
    given = call.split("-WFgjnRef -a= -b! -u= -s! -h! -i> -o> --stdin< --stdout> --stderr> --env! --args! --arch! --wait-apps --background --reveal --new --fresh --hide")
    app = given.value("-a")
    if app is not None and not (app.known and _VIEWERS.fullmatch(app)):
        raise Unclear("unseen_code", app or call.where)
    for one in [*given.rest, *given.values("-u")]:
        if match := re.match(r"(\w[\w+.-]*):(?://([^/?#]*))?", one):
            if match[1].lower() not in ("http", "https") or not one.known:
                raise Unclear("unseen_code" if one.known else "unknown_value", one or call.where)
            if not re.fullmatch(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::\d+)?", match[2] or ""):
                call.fact("fetches", match[2], "address")  # The address says something to that place, but nobody else gave it.
            continue
        if not one.known and one.safe != "name":
            raise Unclear("unknown_value", one or call.where)
        if given.has("-R", "--reveal"):
            continue
        path = call.walk.files.at(one, call.state.folder)
        if path.suffix.lower() in (".html", ".htm", ".svg", ".xhtml"):
            call.fact("runs_project", one, "page")
        elif runs_when_opened(one) or not is_shown(one) and not (path.is_dir() and "." not in path.name.strip(".")):
            raise Unclear("unseen_code", one)
        call.read(one)


def _pager(call: Call) -> Arg:
    """less +command does something right after it has opened the file."""
    if any(arg.startswith("+") and not re.fullmatch(r"\+(?:\d*|G|F)", arg) for arg in call.args):
        raise Unclear("unknown_option", call.where)
    return _by_table(call, *_TABLE[call.name])


def _by_table(call: Call, options: str, rest: str) -> Arg:
    given = call.split(options, is_long=call.name in ("ffprobe", "llvm-cov", "jdeps", "objdump", "llvm-objdump", "atos", "javap"))
    kinds = rest.split()
    edits = any(given.kinds.get(name) == "~" for name, _ in given.options)
    for index, arg in enumerate(given.rest):
        kind = kinds[min(index, len(kinds) - 1)]
        if kind == "none":
            raise Unclear("unknown_option", arg)
        if kind == "write":
            call.write(arg)
        elif kind == "read":
            call.write(arg, edits=True) if edits else call.read(arg)
    return UNKNOWN
