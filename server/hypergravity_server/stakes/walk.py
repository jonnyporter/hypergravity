"""Goes through a command the way the shell would, without running anything: which programs start, with which words, in which
folder, and what flows between them.

What a variable or a stream holds is known, or it is known what kind of thing it is, or nothing is known. Where paths meet
again, as after an `if`, only what is the same on all of them stays known."""

from __future__ import annotations

import fnmatch
import os
import re
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import programs
from .facts import SHELL, Effects, Own
from .files import NAMES, NUMBER, UNKNOWN, Arg, Files, is_whole
from .shell import (
    Block, Case, Function, If, List, Loop, Node, Part, Pipe, Redirect, Run, Simple, Sum, Test, Text, Unclear, Var, Word, parse,
)  # fmt: skip
from .variables import is_harmless

_MOST_STEPS = 1500
_MOST_TURNS = 40  # of a loop over known words
_NUMBERS = {"?", "#", "$", "-", "RANDOM", "SECONDS", "LINENO", "UID", "EUID", "PPID", "COLUMNS", "LINES", "EPOCHSECONDS",
            "SHLVL", "OPTIND", "HISTCMD"}  # fmt: skip
Vars = dict[str, "Arg | list[Arg]"]


@dataclass
class State:
    """What one part of a command sees: its folder, variables, functions, and the folders that come first in PATH."""

    folder: Path | None
    vars: Vars = field(default_factory=dict)
    args: list[Arg] = field(default_factory=list)
    functions: dict[str, Node] = field(default_factory=dict)
    paths: list[str] = field(default_factory=list)
    jobs: int = 0
    is_over: bool = False  # after exit, return, break and continue
    inside: tuple[str, ...] = ()  # the functions and scripts that are running

    def copy(self) -> State:
        return replace(self, vars=dict(self.vars), args=list(self.args), functions=dict(self.functions), paths=list(self.paths))

    def take(self, others: Iterable[State]) -> None:
        """Goes on where several ways meet."""
        ways = [way for way in others if not way.is_over] or [replace(self, is_over=True)]
        first, rest = ways[0], ways[1:]
        self.is_over = first.is_over
        self.folder = first.folder if all(way.folder == first.folder for way in rest) else None
        names = dict.fromkeys(name for way in ways for name in way.vars)
        self.vars = {name: _common([way.vars.get(name, Arg("", False, many=True)) for way in ways]) for name in names}
        self.args = first.args if all(_same(way.args, first.args) for way in rest) else [UNKNOWN]
        if any(way.functions != first.functions or way.paths != first.paths for way in rest):
            raise Unclear("not_understood", "function")
        self.functions, self.paths = first.functions, first.paths


def _same(one: Arg | list[Arg], other: Arg | list[Arg]) -> bool:
    if isinstance(one, list) or isinstance(other, list):
        return isinstance(one, list) and isinstance(other, list) and len(one) == len(other) and all(map(_same, one, other))
    return one == other and (one.known, one.many, one.safe, one.made) == (other.known, other.many, other.safe, other.made)


def _common(values: list[Arg | list[Arg]]) -> Arg | list[Arg]:
    if all(_same(value, values[0]) for value in values[1:]):
        return values[0]
    safe = {("number" if re.fullmatch(r"\d+", v) else "") if v.known else v.safe for v in values if isinstance(v, Arg)}
    return Arg("", False, many=True, safe=safe.pop() if len(safe) == 1 and not any(isinstance(v, list) for v in values) else "")


class Walk:
    """One command. All that it would do is added to the effects."""

    def __init__(self, project: Path, effects: Effects, shell: str, own: Own | None = None) -> None:
        self.effects, self.shell, self.files = effects, shell, Files(project, effects, own)
        self.steps = 0
        self.is_lenient = False  # inside a build or a test of the project

    @contextmanager
    def as_project(self, is_lenient: bool) -> Iterator[None]:
        """A script of the project. When it builds or tests, code in it that can't be read is just part of the project."""
        before, self.is_lenient = self.is_lenient, is_lenient
        try:
            yield
        finally:
            self.is_lenient = before

    def step(self) -> None:
        self.steps += 1
        if self.steps > _MOST_STEPS:
            raise Unclear("too_long")

    def missed(self, error: Unclear, where: str) -> Arg:
        """Something that can't be known. What comes behind it is still looked at, it may put more at stake."""
        if error.reason == "too_long":
            raise error
        if self.is_lenient and error.reason in ("unseen_code", "unknown_program"):
            self.effects.add("runs_project", error.name)
        else:
            self.effects.unclear(error.reason, error.name, where[:200])
        return UNKNOWN

    # Commands. Each gives back what it would print.

    def run(self, node: Node, state: State, given: Arg = UNKNOWN) -> Arg:
        """`given` is what it can read from the command before it."""
        self.step()
        if isinstance(node, List):
            return self._list(node, state, given)
        if isinstance(node, Pipe):
            return self._pipe(node, state, given)
        if isinstance(node, Function):
            state.functions[node.name] = node.body
            return Arg("")
        if isinstance(node, Test):
            return self._test(node, state)
        if isinstance(node, Simple):
            try:
                return self._simple(node, state, given)
            except Unclear as error:
                return self.missed(error, node.source)
        out, given = self._files(node.files, state, given)
        if isinstance(node, Block):
            inner = state.copy() if node.is_apart else state
            printed = self.run(node.body, inner, given)
        elif isinstance(node, If):
            printed = self._if(node, state, given)
        elif isinstance(node, Loop):
            printed = self._loop(node, state, given)
        else:
            printed = self._case(node, state, given)
        return Arg("") if out else printed

    def _list(self, node: List, state: State, given: Arg) -> Arg:
        printed: list[Arg] = []
        success = state
        for index, (before, item) in enumerate(node.items):
            beside = index + 1 < len(node.items) and node.items[index + 1][0] == "&"
            if state.is_over and before in ("", ";", "&"):
                break
            if before in ("&&", "||"):
                other = (success if before == "&&" else state).copy()
                other.is_over = False
                printed.append(self.run(item, other, given))
                success = other if before == "&&" else state
                state.take([state, other] if not (before == "||" and state.is_over) else [other])
            else:
                success = state
                if beside:
                    printed.append(self.run(item, state.copy(), given))
                    state.jobs += 1
                else:
                    printed.append(self.run(item, state, given))
        kinds = [p for p in printed if not p.known or p]
        if len(kinds) == 1:
            return kinds[0]
        if all(p.known for p in kinds):
            return Arg("".join(kinds))
        safe = {p.safe if not p.known else "" for p in kinds}
        return Arg("", False, many=True, safe=safe.pop() if len(safe) == 1 else "")

    def _pipe(self, node: Pipe, state: State, given: Arg) -> Arg:
        for index, part in enumerate(node.parts):
            is_last = index == len(node.parts) - 1
            given = self.run(part, state if is_last and self.shell == "zsh" else state.copy(), given)
        return given

    def _if(self, node: If, state: State, given: Arg) -> Arg:
        ways, printed = [], []
        for test, body in node.tests:
            self.run(test, state, given)
            way = state.copy()
            printed.append(self.run(body, way, given))
            ways.append(way)
        other = state.copy()
        printed.append(self.run(node.other, other, given) if node.other else Arg(""))
        state.take([*ways, other])
        return _either(printed)

    def _case(self, node: Case, state: State, given: Arg) -> Arg:
        self.expand(node.word, state)
        ways, printed = [state.copy()], []
        for patterns, body in node.branches:
            for pattern in patterns:
                self.expand(pattern, state)
            way = state.copy()
            printed.append(self.run(body, way, given) if body.items else Arg(""))
            ways.append(way)
        state.take(ways)
        return _either(printed)

    def _loop(self, node: Loop, state: State, given: Arg) -> Arg:
        if node.name:
            words = state.args if node.words is None else [w for word in node.words for w in self.expand(word, state)]
            words = [match for word in words for match in self._matches(word, state)]
            if all(word.known for word in words) and len(words) <= _MOST_TURNS:
                printed = []
                for word in words:
                    self._set(node.name, word, state, "for")
                    printed.append(self.run(node.body, state, given))
                    state.is_over = False
                return _either(printed)
            kinds = {word.safe if not word.known else "" for word in words}
            only = words[0] if len(words) == 1 else Arg("", False, safe=kinds.pop() if len(kinds) == 1 else "")
            self._set(node.name, Arg(only, False, safe=only.safe, made=only.made), state, "for")
        printed_once = Arg("")
        for _ in range(6):  # Until nothing new is learned from one more turn.
            before = state.copy()
            if node.test:
                self.run(node.test, state, given)
            turn = state.copy()
            printed_once = self.run(node.body, turn, given)
            turn.is_over = False
            if node.name:
                turn.vars[node.name] = state.vars[node.name]
            state.take([state, turn])
            if state.folder == before.folder and _same_vars(state.vars, before.vars):
                return Arg("", False, many=True, safe=printed_once.safe)
        raise Unclear("too_long")

    def _test(self, node: Test, state: State) -> Arg:
        if node.is_sum:
            self._sum(node.words[0], state)
            return Arg("")
        words = [arg for word in node.words for arg in self.expand(word, state)]
        self._compares(words)
        return Arg("")

    def _compares(self, words: list[Arg]) -> None:
        """-eq and the like work out both sides as a sum, and a sum can start a program."""
        for index, word in enumerate(words):
            if word in ("-eq", "-ne", "-lt", "-le", "-gt", "-ge"):
                for side in words[max(index - 1, 0) : index] + words[index + 1 : index + 2]:
                    if not (re.fullmatch(r"\s*-?\w*\s*", side) if side.known else side.safe == "number"):
                        raise Unclear("unknown_value", side)

    def _files(self, files: list[Redirect], state: State, given: Arg) -> tuple[bool, Arg]:
        """What < and > do. Says whether the output goes into a file, and what is read."""
        is_out = False
        for file in files:
            if file.op == "<<":
                text = self._text(file.target, state)
                given = text if text.known else UNKNOWN
                continue
            target = self.expand(file.target, state, is_one=True)[0]
            if file.op == "<<<":
                given = Arg(target + "\n") if target.known else Arg("", False, many=True, safe=target.safe)
            elif file.op in ("<&", ">&") and target.known and re.fullmatch(r"\d*-?|p", target):
                is_out = is_out or file.op == ">&" and False
            elif file.op in ("<", "<&"):
                if target.startswith(("/dev/tcp/", "/dev/udp/")):
                    self.files.write(target, state.folder, file.op + target)
                self.files.read(target, state.folder, f"{file.op} {target}")
                given = UNKNOWN
            else:
                self.files.write(target, state.folder, f"{file.op} {target}", adds=file.op in (">>", "&>>", "<>"))
                is_out = is_out or file.op != "<>"
        return is_out, given

    def _simple(self, node: Simple, state: State, given: Arg) -> Arg:
        words = [arg for word in node.words for arg in self.expand(word, state)]
        sets = [(name, adds, self._value(value, state)) for name, adds, value in node.sets]
        is_out, given = self._files(node.files, state, given)
        if not words:
            for name, adds, value in sets:
                self._set(name, value, state, node.source, adds=adds)
            return Arg("")
        env = {}
        for name, _, value in sets:  # Only for this one program.
            env[name] = value
            self.check(name, value, state, node.source)
        printed = self.call(words, state, given, node.source, env)
        return Arg("") if is_out else printed

    def call(self, words: list[Arg], state: State, given: Arg, where: str, env: Vars | None = None) -> Arg:
        """Starts a program, or what the shell has under that name."""
        self.step()
        name = words[0]
        if not name.known or name.many or name.glob:
            raise Unclear("unknown_value", name or where)
        if (body := state.functions.get(name)) is not None:
            if name in state.inside or len(state.inside) > 6:
                raise Unclear("too_long", name)
            outer, state.args, state.inside = (state.args, state.inside), words[1:], (*state.inside, name)
            printed = self.run(body, state, given)
            state.args, state.inside = outer
            state.is_over = False
            return printed
        self.effects.folders.append(state.folder)
        self.effects.commands.append([arg if arg.known else None for arg in words])  # type: ignore[misc]
        return programs.start(self, words, state, given, where[:200], env or {})

    def read_script(self, text: str, state: State, given: Arg, shell: str = "") -> Arg:
        """Text that is run as a command by the same state."""
        self.step()
        return self.run(parse(text, shell or self.shell), state, given)

    # Variables

    def check(self, name: str, value: Arg | list[Arg], state: State, where: str) -> None:
        if name == "PATH" and isinstance(value, Arg):
            self._paths(value, state)
        elif not is_harmless(name, value, self.files):
            raise Unclear("variable", name)

    def _set(self, name: str, value: Arg | list[Arg], state: State, where: str, *, adds: bool = False) -> None:
        if adds:
            old = state.vars.get(name, UNKNOWN)
            if isinstance(old, list) or isinstance(value, list):
                value = [*(old if isinstance(old, list) else [old]), *(value if isinstance(value, list) else [value])]
            else:
                value = Arg(old + value if old.known else old, old.known and value.known)
        self.check(name, value, state, where)
        state.vars[name] = value

    def _paths(self, value: Arg, state: State) -> None:
        """PATH may only grow by folders for tools."""
        if not value.known and not value.endswith("\0"):
            raise Unclear("variable", "PATH")
        first, *_ = value.split("\0")
        parts = [part for part in first.split(":") if part] if first.strip(":") or not value else []
        if not value.endswith("\0") and "\0" not in value and "/usr/bin" not in parts:
            raise Unclear("variable", "PATH")
        found = []
        for part in parts:
            if not is_whole(part) or not programs.is_tool_folder(part, self.files):
                raise Unclear("variable", "PATH")
            found.append(part)
        state.paths = [*found, *state.paths]

    def value_of(self, name: str, state: State) -> Arg | list[Arg]:
        """What a variable holds. Unknown when it wasn't set here."""
        if name.isdigit():
            n = int(name)
            if n == 0:  # In a function it is its name for zsh, and the name of the shell for bash.
                return state.vars.get("0") or (UNKNOWN if state.inside else Arg("/bin/" + self.shell))
            return state.args[n - 1] if n <= len(state.args) and not any(a.many for a in state.args[:n]) else UNKNOWN if any(
                a.many for a in state.args) else Arg("")  # fmt: skip
        if name in ("@", "*"):
            return state.args
        if name in state.vars:
            return state.vars[name]
        if name == "!":  # what this command itself has started
            return Arg("", False, safe="number", made=True)
        if name in _NUMBERS:
            return NUMBER
        if name == "PATH":
            return Arg("\0")  # The one from before, whatever it is
        if name == "HOME":
            return Arg(self.files.home.as_posix())
        if name == "PWD":
            return Arg(state.folder.as_posix()) if state.folder else UNKNOWN
        if name == "TMPDIR":
            return Arg(self.files.temps[-1].as_posix() + "/")
        if name in ("USER", "LOGNAME"):
            return Arg(self.files.home.name)
        return UNKNOWN

    # Words

    def expand(self, word: Word, state: State, *, is_one: bool = False) -> list[Arg]:
        """The words that a program gets for one that is written."""
        found = [arg for parts in _braces(word) for arg in self._parts(parts, state, is_one)]
        if is_one and len(found) != 1:
            return [UNKNOWN if found else Arg("")]
        return found

    def _value(self, value: Word | list[Word], state: State) -> Arg | list[Arg]:
        if value and isinstance(value[0], list):
            return [arg for word in value for arg in self.expand(word, state)]  # type: ignore[arg-type]
        parts = value
        if value and isinstance(value[0], Text) and not value[0].is_quoted and value[0].text == "~":
            parts = [Text(self.files.home.as_posix(), True), *value[1:]]
        return self._text(parts, state)  # type: ignore[arg-type]

    def _text(self, parts: Word, state: State) -> Arg:
        """Everything as one piece of text, as between double quotes."""
        whole = self._parts([_quote(part) for part in parts] or [Text("", True)], state, True)
        return whole[0] if len(whole) == 1 else UNKNOWN

    def _parts(self, parts: Word, state: State, is_one: bool) -> list[Arg]:
        parts = self._first(parts)
        done: list[Arg] = []
        text, pattern, known, safe, made, is_word = "", "", True, "", False, False
        loose = len(parts) == 1  # nothing beside it, so an unknown value may be no word at all
        for part in parts:
            if isinstance(part, Text):
                is_word = True
                if not known:
                    if part.text and safe != "name" and not (safe == "number"):
                        safe = ""
                    if safe and part.text.startswith("/") and ".." in part.text:
                        safe = ""
                    continue
                text += part.text
                pattern += part.text if not part.is_quoted else re.sub(r"([*?\[])", r"[\1]", part.text)
                continue
            values, is_split = self._values(part, state)
            if is_split and not is_one:
                if not values:
                    continue
                if len(values) > 1 or values[0].many:
                    head = values[0]
                    if text or is_word or not loose:
                        many = len(values) > 1 or head.many
                        if not many or not known:
                            values = [head]
                        done.append(Arg(text + head, known and head.known, many=not (known and head.known), safe=head.safe if known else ""))
                        rest = values[1:]
                        if rest and rest[-1].known:
                            done.extend(rest[:-1])
                            text, pattern, known, safe, made, is_word = str(rest[-1]), _escape(rest[-1]), True, "", False, True
                        else:
                            done.extend(rest)
                            text, pattern, known, safe, made, is_word = "", "", True, "", False, False
                            if not rest and head.many:  # More may follow, glued to whatever stands behind it.
                                known, is_word = head.known, False
                        continue
                    done.extend(values)
                    continue
                if not values[0] and values[0].known and not is_word and loose:
                    continue
            value = values[0] if len(values) == 1 else Arg(" ".join(values), all(v.known for v in values))
            is_word = True
            if not known:
                safe = safe if value.safe == safe or value.known and safe else ""
                continue
            text += value
            pattern += _escape(value)
            if not value.known:
                known, safe = False, value.safe
            made = made or value.made
        if is_word or is_one:
            is_glob = bool(re.search(r"[*?]|\[[^\[\]]+\]", re.sub(r"\[[*?\[]\]", "", pattern))) and not is_one and self._is_glob(parts)
            done.append(Arg(text, known, safe=safe, glob=pattern if is_glob else "", made=made))
        return done

    @staticmethod
    def _is_glob(parts: Word) -> bool:
        loose = "".join(part.text for part in parts if isinstance(part, Text) and not part.is_quoted)
        return bool(re.search(r"[*?]|\[.+\]", loose))

    def _matches(self, arg: Arg, state: State) -> list[Arg]:
        if not arg.glob:
            return [arg]
        found = self.files.matches(arg, state.folder)
        return [Arg(arg.glob.split("*")[0].split("?")[0].split("[")[0], False, safe="name")] if found is None else found

    def _first(self, parts: Word) -> Word:
        """What ~ and = mean at the beginning of a word."""
        if not parts or not isinstance(parts[0], Text) or parts[0].is_quoted:
            return parts
        text = parts[0].text
        if text == "~":
            following = parts[1].text if len(parts) > 1 and isinstance(parts[1], Text) else ""
            if len(parts) > 1 and (not following.startswith("/") or parts[1].is_quoted and False):  # type: ignore[union-attr]
                raise Unclear("not_understood", "~" + following)
            return [Text(self.files.home.as_posix(), True), *parts[1:]]
        if text == "=" and self.shell == "zsh" and len(parts) > 1 and isinstance(parts[1], Text) and re.match(r"[\w.+-]", parts[1].text):
            raise Unclear("not_understood", "=" + parts[1].text)
        return parts

    def _values(self, part: Part, state: State) -> tuple[list[Arg], bool]:
        """What a $ stands for, and whether it falls apart into words."""
        if isinstance(part, Sum):
            self._sum(part.parts, state)
            return [NUMBER], False
        if isinstance(part, Run):
            printed = self.run(part.body, state.copy())
            if part.way != "$":
                return [Arg("/dev/fd/", False, safe="number")], False
            if not printed.known:
                return [Arg("", False, many=not part.is_quoted, safe=printed.safe, made=printed.made)], not part.is_quoted
            text = printed.rstrip("\n")
            return ([Arg(text, made=printed.made)], False) if part.is_quoted else ([Arg(w) for w in text.split()], True)
        assert isinstance(part, Var)
        value = self._var(part, state)
        is_list = isinstance(value, list)
        values: list[Arg] = value if isinstance(value, list) else [value]
        if part.is_quoted:
            if is_list and part.name != "*":
                return values, True
            return [Arg(" ".join(values), all(v.known for v in values), safe=values[0].safe if len(values) == 1 else "",
                        made=len(values) == 1 and values[0].made)], False  # fmt: skip
        if self.shell == "zsh" and not part.splits:
            return [v for v in values if v or not v.known], True
        if not all(v.known for v in values):
            return [Arg(v, v.known, many=not v.known, safe=v.safe, made=v.made) for v in values], True
        words = [Arg(w, glob=w if re.search(r"[*?\[]", w) else "") for v in values for w in v.split()]
        return words, True

    def _var(self, part: Var, state: State) -> Arg | list[Arg]:
        value = self.value_of(part.name, state) if part.name else UNKNOWN
        op, inner = part.op, part.arg
        if op == "#":
            return NUMBER
        if op == "[":  # One of a list, or a piece of a text
            self._sum([p for p in inner if not (isinstance(p, Text) and p.text in "@*,")], state)
            index = "".join(p.text for p in inner if isinstance(p, Text))
            if index in ("@", "*") and len(inner) == 1:
                return value if isinstance(value, list) else [value]
            safe = value.safe if isinstance(value, Arg) else ""
            return Arg("", False, safe=safe)
        if isinstance(value, list) and op:
            value = Arg("", False, many=True)
        assert not op or isinstance(value, Arg)
        if not op:
            return value
        if op[0] == ":" and len(op) > 1 and op[1] in "htrealu":
            return self._modified(value, op) if isinstance(value, Arg) else UNKNOWN
        given = self._text(inner, state)
        assert isinstance(value, Arg)
        is_set = part.name in state.vars or part.name.isdigit() or part.name in ("HOME", "PWD", "TMPDIR", "USER")
        if op in (":-", "-", ":=", "=", ":+", "+", ":?", "?"):
            if op[-1] == "=":
                state.vars[part.name] = UNKNOWN
            if op[-1] == "?":
                return value
            if is_set and value.known:
                has = bool(value) if op[0] == ":" else True
                return (value if has else given) if op[-1] != "+" else (given if has else Arg(""))
            return Arg("", False, many=True, safe=value.safe if value.safe and value.safe == given.safe else "")
        if op in ("#", "##", "%", "%%") and value.known and given.known:
            pattern = "".join(p.text if not p.is_quoted else _escape(p.text) for p in inner if isinstance(p, Text))
            return Arg(_cut(value, pattern, op))
        if op in ("/", "//") and value.known and given.known and not re.search(r"[*?\[\\#%]", given):
            old, _, new = given.partition("/")
            return Arg(value.replace(old, new, 1 if op == "/" else -1) if old else value)
        return Arg("", False, safe=value.safe if op in ("#", "##", "%", "%%") and value.safe != "name" else "")

    def _modified(self, value: Arg, op: str) -> Arg:
        if not value.known:
            return Arg("", False, safe=value.safe)
        text = str(value)
        for sign in op.strip(":").split(":"):
            for one in sign:
                if one == "h":
                    text = os.path.dirname(text) or ("/" if text.startswith("/") else ".")
                elif one == "t":
                    text = os.path.basename(text)
                elif one == "r":
                    text = os.path.splitext(text)[0]
                elif one == "e":
                    text = os.path.splitext(text)[1].lstrip(".")
                elif one in "lu":
                    text = text.lower() if one == "l" else text.upper()
                else:
                    return UNKNOWN
        return Arg(text)

    def _sum(self, parts: Word, state: State) -> None:
        """Arithmetic. The text of a variable is worked out as well, and it can start a program, so it has to be a number."""
        text = "".join(part.text if isinstance(part, Text) else "0" for part in parts)
        if not re.fullmatch(r"[\w\s+\-*/%<>=!&|^~?:,().\[\]#]*", text):
            raise Unclear("not_understood", text)
        for part in parts:
            if not isinstance(part, Text):
                for value in self._values(part, state)[0]:
                    self._must_be_number(value)
        for name in re.findall(r"(?<![\w.])[A-Za-z_]\w*", text):
            if name in state.vars:
                value = state.vars[name]
                for one in value if isinstance(value, list) else [value]:
                    self._must_be_number(one)
        for match in re.finditer(r"([A-Za-z_]\w*)\s*(?:[-+*/%]?=(?!=)|\+\+|--)|(?:\+\+|--)\s*([A-Za-z_]\w*)", text):
            name = match[1] or match[2]
            if not is_harmless(name, NUMBER, self.files) or name == "PATH":
                raise Unclear("variable", name)
            state.vars[name] = NUMBER

    @staticmethod
    def _must_be_number(value: Arg) -> None:
        if not (re.fullmatch(r"\s*[-+]?[\d.]*\s*", value) if value.known else value.safe == "number"):
            raise Unclear("unknown_value", value)


def _same_vars(one: Vars, other: Vars) -> bool:
    return one.keys() == other.keys() and all(_same(value, other[name]) for name, value in one.items())


def _either(printed: list[Arg]) -> Arg:
    kinds = [p for p in printed if not p.known or p]
    if len(printed) == 1:
        return printed[0]
    safe = {p.safe if not p.known else "" for p in kinds}
    return Arg("", False, many=True, safe=safe.pop() if len(safe) == 1 else "") if kinds else Arg("")


def _quote(part: Part) -> Part:
    if isinstance(part, Text):
        return Text(part.text, True)
    return replace(part, is_quoted=True) if isinstance(part, (Var, Run)) else part


def _escape(text: str) -> str:
    return re.sub(r"([*?\[])", r"[\1]", text)


def _cut(value: str, pattern: str, op: str) -> str:
    """${x#pattern} and ${x%pattern}: the shortest or the longest piece at one end goes."""
    match = re.compile(fnmatch.translate(pattern)).match
    lengths = range(len(value) + 1) if len(op) == 1 else range(len(value), -1, -1)
    if op[0] == "#":
        return next((value[n:] for n in lengths if match(value[:n])), value)
    return next((value[: len(value) - n] for n in lengths if match(value[len(value) - n :])), value)


def _braces(word: Word) -> list[Word]:
    """a{b,c} and {1..3}, as words of their own."""
    opened = [i for i, part in enumerate(word) if isinstance(part, Text) and not part.is_quoted and part.text == "{"]
    for start in opened:
        depth, pieces, piece = 0, [], []  # type: ignore[var-annotated]
        for end in range(start, len(word)):
            part = word[end]
            sign = part.text if isinstance(part, Text) and not part.is_quoted else ""
            depth += {"{": 1, "}": -1}.get(sign, 0)
            if depth == 0:
                pieces.append(piece)
                break
            if sign and depth == 1 and "," in sign:
                first, *more = sign.split(",")
                piece.append(Text(first))
                for text in more:
                    pieces.append(piece)
                    piece = [Text(text)] if text else []
            elif end > start:
                piece.append(part)
        else:
            return [word]
        if len(pieces) == 1:
            inside = "".join(p.text if isinstance(p, Text) and not p.is_quoted else "\0" for p in pieces[0])
            match = re.fullmatch(r"(-?\d{1,6})\.\.(-?\d{1,6})|([a-zA-Z])\.\.([a-zA-Z])", inside)
            if not match:
                if ".." in inside:
                    raise Unclear("not_understood", "{" + inside + "}")
                continue
            low, high = (int(match[1]), int(match[2])) if match[1] else (ord(match[3]), ord(match[4]))
            if abs(high - low) > 200 or match[1] and any(re.match(r"-?0\d", n) for n in match.groups()[:2] if n):
                raise Unclear("too_long", "{" + inside + "}")
            numbers = range(low, high + 1) if low <= high else range(low, high - 1, -1)
            pieces = [[Text(str(n) if match[1] else chr(n))] for n in numbers]
        words = [[*word[:start], *(piece or [Text("", True)]), *word[end + 1 :]] for piece in pieces]
        found = [one for more in words for one in _braces(more)]
        if len(found) > 400:
            raise Unclear("too_long")
        return found
    return [word]


def of_command(command: str, folder: Path | str, project: Path | str, shell: str = SHELL, own: Own | None = None) -> Effects:
    """What a command would do, when it is run in this folder by `zsh -c` or `bash -c`. Nothing is run to find out.
    `own`: the files that the agent made in this session."""
    effects = Effects()
    try:
        walk = Walk(Path(project), effects, shell, own)
        walk.run(parse(command, shell), State(Path(os.path.realpath(folder))))
    except Unclear as error:
        effects.unclear(error.reason, error.name)
    except Exception as error:  # Whatever goes wrong in here, somebody has to look.
        effects.unclear("failed", type(error).__name__)
    return effects
