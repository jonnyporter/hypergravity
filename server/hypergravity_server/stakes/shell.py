"""Reads a command as zsh and bash do, into a small tree. What it does not know for certain ends in Unclear.

It knows the part of both languages that people and agents write. Everything else is refused, not guessed at: options
that change the language, aliases, extended patterns, short loops, unusual flags."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

LONGEST = 65_536
_DEEPEST = 12


class Unclear(Exception):
    """Nobody can say what this does. The reason is one of facts.REASONS."""

    def __init__(self, reason: str, name: str = "") -> None:
        super().__init__(reason, name)
        self.reason, self.name = reason, name


# The parts of a word


@dataclass(slots=True)
class Text:
    text: str
    is_quoted: bool = False


@dataclass(slots=True)
class Var:
    """$name or ${name...}. `op` with `arg` is what is done to it, such as ":-" with a default."""

    name: str
    is_quoted: bool = False
    op: str = ""
    arg: list[Part] = field(default_factory=list)
    splits: bool = False


@dataclass(slots=True)
class Run:
    """$(...), `...`, and with a way also <(...), >(...) and =(...)."""

    body: List
    is_quoted: bool = False
    way: str = "$"


@dataclass(slots=True)
class Sum:
    """$((...))"""

    parts: list[Part]


Part = Text | Var | Run | Sum
Word = list[Part]


# Commands


@dataclass(slots=True)
class Redirect:
    op: str  # < > >> >| <> &> &>> <<< << <& >&
    target: Word
    is_literal: bool = False  # for a here-document whose end is quoted


@dataclass(slots=True)
class Simple:
    sets: list[tuple[str, bool, Word | list[Word]]]  # name, whether it is added to, a word or the words of a list
    words: list[Word]
    files: list[Redirect]
    source: str = ""


@dataclass(slots=True)
class List:
    items: list[tuple[str, Node]]  # What stands before each: "" ";" "&&" "||", and "&" when the one before runs beside it


@dataclass(slots=True)
class Pipe:
    parts: list[Node]


@dataclass(slots=True)
class Block:
    body: List
    is_apart: bool  # ( ) has its own folder and variables, { } has not
    files: list[Redirect] = field(default_factory=list)


@dataclass(slots=True)
class If:
    tests: list[tuple[List, List]]
    other: List | None
    files: list[Redirect] = field(default_factory=list)


@dataclass(slots=True)
class Loop:
    name: str  # of the variable. Empty for while and until
    words: list[Word] | None  # None: the arguments
    test: List | None
    body: List
    files: list[Redirect] = field(default_factory=list)


@dataclass(slots=True)
class Case:
    word: Word
    branches: list[tuple[list[Word], List]]
    files: list[Redirect] = field(default_factory=list)


@dataclass(slots=True)
class Function:
    name: str
    body: Node


@dataclass(slots=True)
class Test:
    """[[ ... ]]: its words, and (( ... )): one word."""

    words: list[Word]
    is_sum: bool = False


Node = Simple | List | Pipe | Block | If | Loop | Case | Function | Test

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_SPACE = re.compile(r"(?:[ \t]|\\\n)*")
_PLAIN = re.compile(r"[^\s\\'\"`$;&|<>()#{}~=*?\[\]^!]+")
_ASSIGN = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)(\+?)=")
_REDIRECT = re.compile(r"(\d*)(&>>|&>\||&>|<<<|<<-|<<|<>|<&|>>\||>>|>&|>\||>!|<|>)")
_CLOSERS = {"then", "elif", "else", "fi", "do", "done", "esac", "}"}
_WORDS = _CLOSERS | {"if", "for", "while", "until", "case", "{", "!", "[[", "function", "select", "repeat", "foreach", "end",
                     "time", "coproc", "in", "nocorrect", "noglob"}  # fmt: skip
_ESCAPES = {"n": "\n", "t": "\t", "\\": "\\", "'": "'", '"': '"', "a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b",
            "f": "\f", "r": "\r", "v": "\v", "?": "?"}  # fmt: skip
# Flags of a zsh expansion that only change the text: case, splitting, joining, sorting, quoting.
_FLAGS = re.compile(r"\((?:[fFoOuULCkvqQ@#0ntiwWAz]|[jsp]:[^:()$`]*:|[js]\.[^.()$`]*\.|[js]/[^/()$`]*/|[js],[^,()$`]*,)+\)")
# What may follow a pattern of zsh: which files, in which order, how many. No e and no +, those run code.
_GLOB_GROUP = re.compile(r"\((?:[NDn./@=*rwxoOmLcaku^,\[\]\d+-]*(?<!\+)(?::[htre])*|[\w.*?-]*(?:\|[\w.*?-]*)+)\)")


def parse(text: str, shell: str) -> List:
    if len(text) > LONGEST:
        raise Unclear("too_long")
    if "\0" in text or shell not in ("zsh", "bash", "sh"):
        raise Unclear("not_understood")
    reader = _Reader(text, shell == "zsh", 0)
    body = reader.list(())
    if reader.at < len(text) or reader.waiting:
        raise Unclear("not_understood", text[reader.at :][:40])
    return body


def quoted(text: str, shell: str) -> Word:
    """Text in which only $ and ` count, as in a here-document."""
    reader = _Reader(text, shell == "zsh", 1)
    return reader.quoted("")


class _Reader:
    def __init__(self, text: str, is_zsh: bool, depth: int) -> None:
        self.text, self.is_zsh, self.depth, self.at = text, is_zsh, depth, 0
        self.is_name = False  # reading the first word of a command
        self.waiting: list[tuple[Redirect, str, bool]] = []  # here-documents whose text comes after this line
        if depth > _DEEPEST:
            raise Unclear("too_long")

    def refuse(self) -> Unclear:
        return Unclear("not_understood", self.text[max(self.at - 10, 0) :][:40])

    # Moving on

    def has(self, *starts: str) -> bool:
        return self.text.startswith(starts, self.at)

    def blanks(self) -> None:
        self.at = _SPACE.match(self.text, self.at).end()  # type: ignore[union-attr]
        if self.has("#") and (self.at == 0 or self.text[self.at - 1] in " \t\n;&|()"):
            end = self.text.find("\n", self.at)
            self.at = len(self.text) if end < 0 else end

    def lines(self) -> None:
        """Over blanks, comments and line ends, and over the here-documents that belong to the line before."""
        while True:
            self.blanks()
            if not self.has("\n"):
                return
            self.at += 1
            for redirect, end, is_tabbed in self.waiting:
                self.document(redirect, end, is_tabbed)
            self.waiting.clear()

    def document(self, redirect: Redirect, end: str, is_tabbed: bool) -> None:
        start = self.at
        while True:
            stop = self.text.find("\n", self.at)
            line = self.text[self.at : stop if stop >= 0 else len(self.text)]
            if (line.lstrip("\t") if is_tabbed else line) == end:
                break
            if stop < 0:
                raise self.refuse()  # The shell takes the rest as text, with a warning. Nobody means that.
            self.at = stop + 1
        body = self.text[start : self.at]
        self.at += len(line)
        if is_tabbed:
            body = re.sub(r"^\t+", "", body, flags=re.M)
        redirect.target = [Text(body, True)] if redirect.is_literal else quoted(body, "zsh" if self.is_zsh else "bash")

    def word_ahead(self) -> str:
        """The plain word that comes next, if it is one of those with a meaning of its own."""
        match = re.compile(r"[a-z]+(?=[\s;&|()<>]|$)|[{}!](?=[\s;&|()]|$)|\[\[(?=\s)").match(self.text, self.at)
        return match[0] if match and match[0] in _WORDS else ""

    def expect(self, word: str) -> None:
        self.lines()
        if self.word_ahead() != word:
            raise self.refuse()
        self.at += len(word)

    # Commands

    def list(self, ends: tuple[str, ...]) -> List:
        """Commands one after the other, up to one of these words, a closing bracket or the end."""
        items: list[tuple[str, Node]] = []
        before = ""
        while True:
            self.lines()
            if self.at >= len(self.text) or self.has(")", ";;", ";&", ";|") or self.word_ahead() in ends:
                return List(items)
            items.append((before, self.pipe()))
            self.blanks()
            before = ";"
            if self.has("&&", "||"):
                before = self.text[self.at : self.at + 2]
                self.at += 2
                self.lines()
                if self.at >= len(self.text) or self.has(")", ";", "&", "|") or self.word_ahead() in _CLOSERS:
                    raise self.refuse()
            elif self.has(";;", ";&", ";|"):
                return List(items)
            elif self.has("&"):
                before = "&"
                self.at += 2 if self.has("&!", "&|") and self.is_zsh else 1
            elif self.has(";"):
                self.at += 1
            elif not self.has("\n", ")") and self.at < len(self.text) and self.word_ahead() not in ends:
                raise self.refuse()

    def pipe(self) -> Node:
        while self.word_ahead() in ("!", "time", "nocorrect"):
            self.at += len(self.word_ahead())
            self.blanks()
        parts = [self.command()]
        while True:
            self.blanks()
            if not self.has("|") or self.has("||"):
                return parts[0] if len(parts) == 1 else Pipe(parts)
            self.at += 2 if self.has("|&") else 1
            self.lines()
            parts.append(self.command())

    def command(self) -> Node:
        word = self.word_ahead()
        if self.has("(("):
            return self.sum()
        if self.has("("):
            self.at += 1
            block = Block(self.deeper(()), True)
            self.close(")")
            return self.after(block)
        if not word or word == "in":
            return self.simple()
        self.at += len(word)
        if word == "{":
            block = Block(self.deeper(("}",)), False)
            self.expect("}")
            return self.after(block)
        if word == "[[":
            return self.test()
        if word == "if":
            return self.after(self.condition())
        if word == "for":
            return self.after(self.loop())
        if word in ("while", "until"):
            test = self.deeper(("do",))
            return self.after(Loop("", None, test, self.body()))
        if word == "case":
            return self.after(self.choice())
        if word == "function":
            self.blanks()
            return self.function(self.name())
        raise self.refuse()

    def deeper(self, ends: tuple[str, ...]) -> List:
        self.depth += 1
        if self.depth > _DEEPEST:
            raise Unclear("too_long")
        body = self.list(ends)
        self.depth -= 1
        if not body.items:
            raise self.refuse()
        return body

    def close(self, sign: str) -> None:
        self.lines()
        if not self.has(sign):
            raise self.refuse()
        self.at += len(sign)

    def body(self) -> List:
        self.expect("do")
        body = self.deeper(("done",))
        self.expect("done")
        return body

    def after(self, node: Block | If | Loop | Case) -> Node:
        """What a whole block reads and writes."""
        while True:
            self.blanks()
            if not (redirect := self.redirect()):
                return node
            node.files.append(redirect)

    def condition(self) -> If:
        tests = []
        while True:
            test = self.deeper(("then",))
            self.expect("then")
            tests.append((test, self.deeper(("elif", "else", "fi"))))
            word = self.word_ahead()
            self.at += len(word)
            if word == "elif":
                continue
            other = self.deeper(("fi",)) if word == "else" else None
            if word == "else":
                self.expect("fi")
            elif word != "fi":
                raise self.refuse()
            return If(tests, other)

    def loop(self) -> Loop:
        self.blanks()
        if self.has("(("):
            test = self.sum()
            self.blanks()
            self.at += self.has(";")
            return Loop("", None, List([("", test)]), self.body())
        name = self.name()
        self.lines()
        words: list[Word] | None = None
        if self.word_ahead() == "in":
            self.at += 2
            words = []
            while True:
                self.blanks()
                if self.has(";", "\n"):
                    break
                words.append(self.word())
        self.at += self.has(";")
        return Loop(name, words, None, self.body())

    def choice(self) -> Case:
        self.blanks()
        word, branches = self.word(), []
        self.expect("in")
        while True:
            self.lines()
            if self.word_ahead() == "esac":
                self.at += 4
                return Case(word, branches)
            self.at += self.has("(")
            patterns = []
            while True:
                self.blanks()
                patterns.append(self.word())
                self.blanks()
                if self.has(")"):
                    break
                self.close("|")
            self.at += 1
            branches.append((patterns, self.list(("esac",))))
            if self.has(";;", ";&", ";|"):
                self.at += 2

    def name(self) -> str:
        match = _NAME.match(self.text, self.at)
        if not match:
            raise self.refuse()
        self.at = match.end()
        return match[0]

    def function(self, name: str) -> Function:
        self.blanks()
        if self.has("("):
            self.at += 1
            self.blanks()
            self.close(")")
        self.lines()
        if self.word_ahead() != "{" and not self.has("("):
            raise self.refuse()
        return Function(name, self.command())

    def sum(self) -> Test:
        """(( ... ))"""
        self.at += 2
        parts = self.until("))")
        return Test([parts], True)

    def test(self) -> Test:
        """[[ ... ]]: only what stands in its words can do something."""
        words: list[Word] = []
        while True:
            self.lines()
            if self.at >= len(self.text):
                raise self.refuse()
            if self.word_ahead() == "" and self.has("]]"):
                self.at += 2
                return Test(words)
            if self.has("&&", "||"):
                self.at += 2
            elif self.has("(", ")", "<", ">"):
                self.at += 1
            elif words and [p.text for p in words[-1] if isinstance(p, Text)] == ["=~"]:
                words.append(self.pattern())
            else:
                words.append(self.word())

    def pattern(self) -> Word:
        """The expression after =~, in which brackets and bars are signs like any other."""
        parts: Word = []
        depth = 0
        while self.at < len(self.text) and (depth or self.text[self.at] not in " \t\n"):
            sign = self.text[self.at]
            if sign in "()|":
                depth += {"(": 1, ")": -1, "|": 0}[sign]
                self.at += 1
                parts.append(Text(sign))
            elif not self.part(parts):
                raise self.refuse()
        return parts

    def simple(self) -> Node:
        start = self.at
        command = Simple([], [], [])
        while True:
            self.blanks()
            if self.at >= len(self.text) or self.has(";", "\n", ")", "|") or self.has("&") and not self.has("&>"):
                break
            if self.is_zsh and self.word_ahead() == "}":
                break
            if redirect := self.redirect():
                command.files.append(redirect)
                continue
            if not command.words and (match := _ASSIGN.match(self.text, self.at)):
                self.at = match.end()
                command.sets.append((match[1], bool(match[2]), self.value()))
                continue
            is_first, self.is_name = self.is_name, not command.words
            word = self.word()
            self.is_name = is_first
            if re.compile(r"[ \t]*\(").match(self.text, self.at):  # The names before () become functions, in zsh all of them.
                if not (command.words or command.sets or command.files) and len(word) == 1 and isinstance(word[0], Text) and _NAME.fullmatch(word[0].text):
                    return self.function(word[0].text)
                raise self.refuse()
            command.words.append(word)
        if not (command.words or command.sets or command.files):
            raise self.refuse()
        command.source = self.text[start : self.at].strip()
        return command

    def value(self) -> Word | list[Word]:
        """What stands after the = of an assignment: a word, or a list in brackets."""
        if not self.has("("):
            return [] if self.at >= len(self.text) or self.has(" ", "\t", "\n", ";", "&", "|", ")") else self.word(True)
        self.at += 1
        words = []
        while True:
            self.lines()
            if self.has(")"):
                self.at += 1
                return words
            words.append(self.word())

    def redirect(self) -> Redirect | None:
        match = _REDIRECT.match(self.text, self.at)
        if not match or self.has("<(", ">(", "<<("):
            return None
        self.at = match.end()
        op = match[2]
        self.blanks()
        if op in ("<<", "<<-"):
            start = self.at
            word = self.word()
            raw = self.text[start : self.at]
            if any(not isinstance(part, Text) for part in word):
                raise self.refuse()
            redirect = Redirect("<<", [], any(sign in raw for sign in "'\"\\"))
            self.waiting.append((redirect, "".join(part.text for part in word if isinstance(part, Text)), op == "<<-"))
            return redirect
        return Redirect({">!": ">|", ">>|": ">>", "&>|": "&>"}.get(op, op), self.word())

    # Words

    def word(self, is_value: bool = False) -> Word:
        parts: Word = []
        if self.is_zsh and self.has("=(") and not is_value:
            self.at += 1
            return [self.command_in(False, "=")]
        while self.at < len(self.text) and self.part(parts):
            pass
        if not parts:
            raise self.refuse()
        return parts

    def part(self, parts: Word) -> bool:
        """The next piece of a word. False when the word is over."""
        text, sign = self.text, self.text[self.at]
        if match := _PLAIN.match(text, self.at):
            self.at = match.end()
            parts.append(Text(match[0]))
        elif sign in " \t\n;&|)":
            return False
        elif sign == "\\":
            if self.at + 1 >= len(text):
                raise self.refuse()
            if text[self.at + 1] != "\n":
                parts.append(Text(text[self.at + 1], True))
            self.at += 2
        elif sign == "'":
            end = text.find("'", self.at + 1)
            if end < 0:
                raise self.refuse()
            parts.append(Text(text[self.at + 1 : end], True))
            self.at = end + 1
        elif sign == '"':
            self.at += 1
            parts.extend(self.quoted('"') or [Text("", True)])
        elif sign == "$":
            parts.append(self.dollar(False))
        elif sign == "`":
            parts.append(self.backtick(False))
        elif sign in "<>":
            if not self.has("<(", ">("):
                return False
            self.at += 1
            parts.append(self.command_in(False, sign))
        elif sign == "(":
            match = _GLOB_GROUP.match(text, self.at) if self.is_zsh and parts and not self.is_name else None
            if not match or len(match[0]) == 2:
                raise self.refuse()
            self.at = match.end()
            parts.append(Text("*" if "|" in match[0] else ""))
        else:
            self.at += 1
            parts.append(Text(sign))
        return True

    def quoted(self, end: str) -> Word:
        """The inside of double quotes, or a whole text when there is no end."""
        parts: Word = []
        stop = re.compile(r'[\\$`"]' if end else r"[\\$`]")
        while True:
            match = stop.search(self.text, self.at)
            until = match.start() if match else len(self.text)
            if until > self.at:
                parts.append(Text(self.text[self.at : until], True))
            self.at = until
            if not match:
                if end:
                    raise self.refuse()
                return parts
            sign = match[0]
            if sign == end:
                self.at += 1
                return parts
            if sign == "\\":
                following = self.text[self.at + 1 : self.at + 2]
                if following != "\n":
                    escapes = '$`"\\' if end else "$`\\"
                    parts.append(Text(following if following and following in escapes else "\\" + following, True))
                self.at += 2
            else:
                parts.append(self.dollar(True) if sign == "$" else self.backtick(True))

    def backtick(self, is_quoted: bool) -> Run:
        end = self.at + 1
        while end < len(self.text) and self.text[end] != "`":
            end += 2 if self.text[end] == "\\" else 1
        if end >= len(self.text):
            raise self.refuse()
        inside = re.sub(r'\\([`$\\"])' if is_quoted else r"\\([`$\\])", r"\1", self.text[self.at + 1 : end])
        self.at = end + 1
        reader = _Reader(inside, self.is_zsh, self.depth + 1)
        body = reader.list(())
        if reader.at < len(inside) or reader.waiting:
            raise self.refuse()
        return Run(body, is_quoted)

    def command_in(self, is_quoted: bool, way: str) -> Run:
        self.at += 1
        outer, self.waiting = self.waiting, []
        self.depth += 1
        if self.depth > _DEEPEST:
            raise Unclear("too_long")
        body = self.list(())
        self.lines()
        if self.waiting:
            raise self.refuse()
        self.depth -= 1
        self.waiting = outer
        self.close(")")
        return Run(body, is_quoted, way)

    def dollar(self, is_quoted: bool) -> Part:
        self.at += 1
        if self.has("(("):
            self.at += 2
            return Sum(self.until("))"))
        if self.has("("):
            return self.command_in(is_quoted, "$")
        if self.has("{"):
            self.at += 1
            return self.braces(is_quoted)
        if self.has("'") and not is_quoted:
            return self.escaped()
        if self.has('"') and not is_quoted or self.has("["):
            raise self.refuse()
        match = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d|[@*#?$!-]").match(self.text, self.at)
        if not match:
            return Text("$", is_quoted)
        name = match[0]
        self.at = match.end()
        if self.is_zsh:
            if name == "#" and re.match(r"[\w@*]", self.text[self.at : self.at + 1]):
                raise self.refuse()  # $#name is the length of it
            if self.has("[") and name not in "?$!#-":
                self.at += 1
                return Var(name, is_quoted, "[", self.until("]"))
            if match := re.compile(r"(?::[htre](?![A-Za-z0-9]))+").match(self.text, self.at):
                self.at = match.end()
                return Var(name, is_quoted, match[0])
            if re.compile(r":[a-zA-Z&](?<!:p)").match(self.text, self.at):
                raise self.refuse()
        return Var(name, is_quoted)

    def escaped(self) -> Text:
        """$'...'"""
        found = []
        self.at += 1
        while not self.has("'"):
            sign = self.text[self.at : self.at + 1]
            if not sign:
                raise self.refuse()
            self.at += 1
            if sign != "\\":
                found.append(sign)
                continue
            match = re.compile(r"x([0-9a-fA-F]{1,2})|u([0-9a-fA-F]{1,4})|U([0-9a-fA-F]{1,8})|([0-7]{1,3})|(.)", re.S).match(self.text, self.at)
            if not match or match[5] and match[5] not in _ESCAPES:
                raise self.refuse()
            code = match[1] or match[2] or match[3]
            found.append(_ESCAPES[match[5]] if match[5] else chr(int(code, 16) if code else int(match[4], 8) & 255))
            self.at = match.end()
        self.at += 1
        if "\0" in found:
            raise self.refuse()
        return Text("".join(found), True)

    def until(self, end: str) -> Word:
        """The parts of a sum or of what stands in square brackets, up to its end."""
        parts: Word = []
        depth = 0
        while depth or not self.has(end):
            if self.at >= len(self.text):
                raise self.refuse()
            sign = self.text[self.at]
            if sign in "\"'\\`\n;" or self.has("$'", '$"'):
                raise self.refuse()
            if sign == "$":
                parts.append(self.dollar(True))
                continue
            depth += {"(": 1, "[": 1, ")": -1, "]": -1}.get(sign, 0)
            if depth < 0:
                raise self.refuse()
            parts.append(Text(sign, True))
            self.at += 1
        self.at += len(end)
        return parts

    def braces(self, is_quoted: bool) -> Var:
        """${...}"""
        splits = False
        if self.is_zsh:
            if self.has("("):
                match = _FLAGS.match(self.text, self.at)
                if not match:
                    raise self.refuse()
                self.at, splits = match.end(), True
            if self.has("="):
                self.at, splits = self.at + 1, True
        if self.has("#") and not self.has("#}"):
            self.at += 1
            match = re.compile(r"([A-Za-z_]\w*|\d+|[@*])(?:\[[@*]\])?\}").match(self.text, self.at)
            if not match:
                raise self.refuse()
            self.at = match.end()
            return Var(match[1], is_quoted, "#")
        match = re.compile(r"[A-Za-z_]\w*|\d+|[@*#?$!-]").match(self.text, self.at)
        if match and match[0] == "!" and not self.has("!}") or not match and not (splits and self.has(":-")):
            raise self.refuse()
        name = match[0] if match else ""
        self.at = match.end() if match else self.at
        op = ""
        index: Word = []
        if self.has("["):
            self.at += 1
            index = self.until("]")
            op = "["
        if self.has("}"):
            self.at += 1
            return Var(name, is_quoted, op, index, splits)
        if self.is_zsh and (match := re.compile(r"(?::[htrealu])+\}").match(self.text, self.at)):
            self.at = match.end()
            return Var(name, is_quoted, match[0][:-1] if not op else "[", index, splits)
        match = re.compile(r":[-=?+]|[-=?+]|##?|%%?|//?[#%]?|:(?=[\s\d$(-])|\^\^?|,,?").match(self.text, self.at)
        if not match or match[0][0] in "^," and self.is_zsh:
            raise self.refuse()
        self.at = match.end()
        arg = self.until("}") if match[0] == ":" else self.inside(is_quoted)
        return Var(name, is_quoted, "[" if op else match[0], index + arg, splits)

    def inside(self, is_quoted: bool) -> Word:
        """A word up to the closing brace, in which blanks and other signs are signs like any other."""
        parts: Word = []
        while not self.has("}"):
            if self.at >= len(self.text):
                raise self.refuse()
            sign = self.text[self.at]
            if is_quoted and sign == "'":
                raise self.refuse()  # Both shells read this in their own way.
            if sign in " \t\n;&|()<>{":
                if self.has("<(", ">("):
                    raise self.refuse()
                parts.append(Text(sign, is_quoted))
                self.at += 1
            elif not self.part(parts):
                raise self.refuse()
        self.at += 1
        return parts
