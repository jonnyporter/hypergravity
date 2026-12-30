"""Commands for PowerShell and for cmd, put into the words that sh has for the same, so that all that is known about those counts
here as well. Nothing is guessed: what has no such words stays a program that nobody knows, and the rest is still looked at."""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field

from .shell import LONGEST, Unclear

_UNKNOWN = '"$_"'  # Nobody has set it, so nobody knows what it holds.
_VARIABLES = {
    "home": "${HOME}", "env:userprofile": "${HOME}", "env:home": "${HOME}", "pwd": "${PWD}", "env:temp": "${TMPDIR%/}", "env:tmp": "${TMPDIR%/}",
    "env:appdata": "${HOME}/AppData/Roaming", "env:localappdata": "${HOME}/AppData/Local", "env:username": "${USER}", "null": "/dev/null",
}  # fmt: skip
_NAMES = {
    "remove-item": "ri rm rmdir del erase rd", "get-content": "gc cat type", "get-childitem": "gci ls dir", "set-content": "sc", "add-content": "ac",
    "clear-content": "clc", "out-file": "", "tee-object": "tee", "new-item": "ni", "mkdir": "md", "move-item": "mi mv move", "copy-item": "cpi cp copy",
    "rename-item": "rni ren", "set-location": "sl cd chdir", "push-location": "pushd", "pop-location": "popd", "stop-process": "spps kill",
    "invoke-webrequest": "iwr", "invoke-restmethod": "irm", "invoke-expression": "iex", "start-process": "saps start", "write-output": "echo write",
    "select-string": "sls", "foreach-object": "foreach %", "where-object": "where ?", "get-clipboard": "gcb", "set-clipboard": "scb",
}  # fmt: skip
_CMDLETS = {short: name for name, others in _NAMES.items() for short in (name, *others.split())}
_OF_CMD = set("del erase rd rmdir type dir copy move ren md mkdir echo cd chdir start".split())
# Parameters with a value, and those without. PowerShell takes any beginning of a name, and the first one here wins.
_VALUED = """path literalpath lp pspath destination itemtype type name newname value target filepath uri method body headers infile outfile argumentlist
    verb pattern command erroraction ea warningaction wa informationaction errorvariable outvariable filter include exclude encoding credential stream
    depth totalcount head first tail last delimiter readcount width skip property inputobject id contenttype useragent timeoutsec websession
    workingdirectory context foregroundcolor""".split()
_SWITCHES = "recurse force confirm whatif verbose raw append noclobber passthru usebasicparsing nonewline wait nonewwindow file directory hidden".split()
_QUIET = re.compile(
    r"(?:get|test|measure|format|select|where|sort|group|compare|convertfrom|convertto|join|split|resolve|write|show|find)-[a-z]+|"
    r"out-(?:string|null|host)|foreach-object|start-sleep|select|sort|measure|gm|ft|fl|gi|gl|gps|gsv|gcm|group|compare|diff|tasklist|systeminfo|ver|findstr|cls"
)
_CHANGES = re.compile(
    r"(?:set|new|remove|clear|add|enable|disable|install|uninstall|update|register|unregister|start|restart|stop|suspend|resume|rename|grant|revoke|"
    r"format|initialize|resize|mount|dismount|import|export|checkpoint|restore|repair|optimize)-(?!(?:item|object|variable|date|csv|clixml|alias|module)$)[a-z]+"
)
_NOT_FILES = re.compile(r"(?:hk\w+|registry|cert|wsman|variable|function|alias)::?", re.I)
_WORDS = re.compile(
    r"(?:else)?if|else|foreach|for|while|do|switch|try|catch|finally|function|param|return|throw|exit|until|begin|process|end"
)
_FILE = ("path", "literalpath", "lp", "pspath")


@dataclass
class _Word:
    """`source` is how sh writes it. `text` is what it says, or None when that is only known later."""

    source: str
    text: str | None
    is_bare: bool = False


@dataclass
class _Statement:
    before: str  # "" ";" "&&" "||" "|"
    words: list[_Word] = field(default_factory=list)
    is_started: bool = False  # with & or a dot before it, so also a text in quotes is the name of a program
    files: list[str] = field(default_factory=list)
    blocks: list[str] = field(default_factory=list)  # code in { } and ( )


def translated(text: str, *, is_cmd: bool = False, depth: int = 0) -> str:
    """The same for sh, one line for each command."""
    if len(text) > LONGEST or depth > 6:
        raise Unclear("too_long")
    if is_cmd:
        text = re.sub(r"%(\w+)%", r"$env:\1", text)
        if "^" in text or "%" in text:
            raise Unclear("not_understood")
    lines, line = [], ""
    for statement in _statements(text):
        source = _command(statement, is_cmd, depth)
        if statement.before in ("|", "&&", "||") and line:
            line += f" {statement.before} {source}"
        else:
            lines, line = [*lines, line], source
        lines += [translated(block, depth=depth + 1) for block in statement.blocks]
    return "\n".join(one for one in [*lines, line] if one.strip()) or "true"


# Reading


def _statements(text: str) -> list[_Statement]:
    found = [_Statement("")]
    at, end = 0, len(text)
    while at < end:
        sign, two, now = text[at], text[at : at + 2], found[-1]
        if sign in " \t\r,":
            at += 1
        elif two in ("`\n", "`\r"):
            at += 2
        elif two == "<#":
            at = _behind(text, text.find("#>", at), 2)
        elif sign == "#":
            at = text.find("\n", at) if "\n" in text[at:] else end
        elif two in ("&&", "||"):
            found.append(_Statement(two))
            at += 2
        elif sign in ";\n|":
            found.append(_Statement("|" if sign == "|" else ";"))
            at += 1
        elif sign == "&":  # Starts what stands behind it, or lets what stands before it run beside the rest.
            if now.words:
                found.append(_Statement(";"))
            found[-1].is_started = True
            at += 1
        elif sign == "." and text[at + 1 : at + 2] in (" ", "\t") and not now.words:
            now.is_started = True
            at += 1
        elif sent := re.match(r"(?:\d|\*)?>&\d", text[at:]):
            at += len(sent[0])
        elif out := re.match(r"(?:\d|\*)?(>>?)[ \t]*", text[at:]):
            word, at = _word(text, at + len(out[0]), now)
            now.files.append(f"{out[1]} {word.source}")
        else:
            start = at
            word, at = _word(text, at, now)
            if at == start:
                raise Unclear("not_understood", text[at:][:40])
            now.words.append(word)
    return [one for one in found if one.words or one.files or one.blocks]


def _behind(text: str, at: int, length: int) -> int:
    if at < 0:
        raise Unclear("not_understood", text[:40])
    return at + length


def _word(text: str, at: int, now: _Statement) -> tuple[_Word, int]:
    source, said, is_known, start = "", "", True, at
    while at < len(text) and text[at] not in " \t\r\n;|,&<>)}":
        sign = text[at]
        if here := re.match(r"@(['\"])[ \t]*\r?\n", text[at:]):
            stop = text.find(f"\n{here[1]}@", at)
            inside, at = text[at + len(here[0]) : stop], _behind(text, stop, 3)
            is_plain = here[1] == "'" or "$" not in inside
            source, said, is_known = source + (_quoted(inside) if is_plain else _UNKNOWN), said + inside, is_known and is_plain
        elif sign == "'":
            stop = _behind(text, text.find("'", at + 1), 0)
            while text[stop : stop + 2] == "''":
                stop = _behind(text, text.find("'", stop + 2), 0)
            inside = text[at + 1 : stop].replace("''", "'")
            source, said, at = source + _quoted(inside), said + inside, stop + 1
        elif sign == '"':
            piece, inside_quotes, at = _in_quotes(text, at + 1, now)
            source, said, is_known = source + piece, said + (inside_quotes or ""), is_known and inside_quotes is not None
        elif sign == "$" and (name := re.match(r"\$(?:\{([\w:]+)\}|((?:env:)?\w+|[_?$]))", text[at:])):
            value = _VARIABLES.get((name[1] or name[2]).lower())
            at += len(name[0])
            if part := re.match(r"(?:\.\w+)+", text[at:]):  # a part of what it holds
                at, value = at + len(part[0]), "$_"
            source += f'"{value or _name(name[1] or name[2])}"'
            said, is_known = said + (value or ""), is_known and value == "/dev/null"
        elif sign in "({[" or text[at : at + 2] in ("$(", "@(", "@{"):
            opens = at if sign in "({[" else at + 1
            stop = _closing(text, opens)
            if text[opens] == "[" and at > start and is_known:  # a pattern
                source, said = source + text[opens:stop], said + text[opens:stop]
            else:
                if text[opens] != "[" and not text.startswith("@{", at):
                    now.blocks.append(text[opens + 1 : stop - 1])
                source, is_known = source + ("" if text[opens] == "{" and text[at] == "{" else _UNKNOWN), False
            at = stop
        elif sign == "`" and at + 1 < len(text):
            source, said, at = source + _quoted(text[at + 1]), said + text[at + 1], at + 2
        else:
            plain = re.match(r"[^\s;|,&<>(){}\[\]'\"$`]+|.", text[at:], re.S)
            assert plain
            is_home = at == start and re.match(r"~(?:[\\/]|$)", plain[0]) is not None
            source, said, at = source + ("~" * is_home + _bare(plain[0][is_home:])), said + plain[0], at + len(plain[0])
    return _Word(source, said.replace("\\", "/") if is_known else None, text[start : start + 1] not in ("'", '"')), at


def _in_quotes(text: str, at: int, now: _Statement) -> tuple[str, str | None, int]:
    """What stands in " ", up to its end: how sh writes it, what it says, and where it ends."""
    source, said, is_known = "", "", True
    while at < len(text):
        sign = text[at]
        if sign == '"' and text[at + 1 : at + 2] != '"':
            return source or "''", said if is_known else None, at + 1
        if sign == '"' or sign == "`" and at + 1 < len(text):
            source, said, at = source + _quoted(text[at + 1]), said + text[at + 1], at + 2
        elif text.startswith("$(", at):
            stop = _closing(text, at + 1)
            now.blocks.append(text[at + 2 : stop - 1])
            source, is_known, at = source + _UNKNOWN, False, stop
        elif sign == "$" and (name := re.match(r"\$(?:\{([\w:]+)\}|((?:env:)?\w+))", text[at:])):
            source += f'"{_VARIABLES.get((name[1] or name[2]).lower()) or _name(name[1] or name[2])}"'
            is_known, at = False, at + len(name[0])
        else:
            plain = re.match(r'[^"`$]+|.', text[at:], re.S)
            assert plain
            source, said, at = source + _quoted(plain[0]), said + plain[0], at + len(plain[0])
    raise Unclear("not_understood", text[:40])


def _closing(text: str, at: int) -> int:
    """The place behind the bracket that closes the one here."""
    pairs, waiting = {"(": ")", "{": "}", "[": "]"}, []
    while at < len(text):
        sign = text[at]
        if sign in "'\"":
            at += 1
            while at < len(text) and text[at] != sign:
                at += 2 if sign == '"' and text[at] == "`" else 1
        elif sign == "`":
            at += 1
        elif sign in pairs:
            waiting.append(pairs[sign])
        elif sign in ")}]":
            if not waiting or waiting.pop() != sign:
                break
            if not waiting:
                return at + 1
        at += 1
    raise Unclear("not_understood", text[:40])


def _name(name: str) -> str:
    """A variable of the script or of the system, under a name that means nothing to sh, unlike IFS or PATH."""
    return "${ps_" + re.sub(r"\W", "_", name.lower()) + "}"


def _quoted(text: str) -> str:
    return shlex.quote(text.replace("\\", "/"))


def _bare(text: str) -> str:
    """A word without quotes. Only * and ? mean something in it."""
    return "".join(one if one in "*?" else shlex.quote(one) for one in re.split(r"([*?])", text.replace("\\", "/")) if one)


# Putting it into other words


def _command(now: _Statement, is_cmd: bool, depth: int) -> str:
    words, files = now.words, "".join(f" {one}" for one in now.files)
    if not words:
        return "true" + files
    first = words[0]
    if first.is_bare and first.source.startswith('"${ps_') and len(words) > 1 and words[1].text in ("=", "+="):
        rest = words[2:]
        if len(rest) == 1 and rest[0].source and not (rest[0].is_bare and re.match(r"[a-zA-Z]", rest[0].text or "")):
            return f"{first.source[3:-2]}{words[1].text}{rest[0].source}"
        return _command(_Statement(now.before, rest, now.files), is_cmd, depth) if rest else "true"
    if not now.is_started and len(words) == 1 and (not first.is_bare or re.fullmatch(r"[\d.]+", first.text or "")):  # only a value
        return f"echo {first.source}{files}"
    if first.text is None:
        return (first.source or "true") + files
    said = first.text.lower()
    if first.is_bare and _WORDS.fullmatch(said) and not (said == "foreach" and now.before == "|"):
        behind = [word for word in words[1:] if word.source not in ("", _UNKNOWN)]
        return _command(_Statement(now.before, behind, now.files), is_cmd, depth) if said in ("return", "do", "else") and behind else "true"
    name = _CMDLETS.get(said, said) if not is_cmd or said in _OF_CMD else said
    if is_cmd and name in _NAMES:  # cmd has its switches behind a slash.
        flags = {word.text.lower() for word in words[1:] if word.text and re.fullmatch(r"/[a-zA-Z?-](?::\S*)?", word.text)}
        words = [first, *(word for word in words[1:] if (word.text or "").lower() not in flags)]
        words += [_Word("-recurse", "-recurse", True)] if flags & {"/s", "/e"} else []
    if name in ("curl", "wget") and any(re.match(r"-(?:uri|outf|useb|met|bod|head|inf)", word.text or "", re.I) for word in words[1:]):
        name = "invoke-webrequest"
    if name == "invoke-expression" and len(words) == 2 and words[1].text is not None:
        return "{ " + translated(words[1].text, depth=depth + 1) + "\n}" + files
    source = _cmdlet(name, _Given(words[1:]), now.before == "|")
    return (" ".join(word.source for word in words) if source is None else source) + files


class _Given:
    """The parameters of a cmdlet, however short they are written, and what stands without one."""

    def __init__(self, words: list[_Word]) -> None:
        self.values: dict[str, list[_Word]] = {}
        self.rest: list[_Word] = []
        waits = ""
        for word in words:
            if not waits and word.is_bare and (option := re.match(r"-([a-zA-Z]+)(:?)", word.text or word.source)):
                short, known = option[1].lower(), (*_SWITCHES, *_VALUED)
                name = short if short in known else next((one for one in known if one.startswith(short)), short)
                self.values.setdefault(name, [])
                waits = name if name in _VALUED and not option[2] else ""
                continue
            (self.values[waits] if waits else self.rest).append(word)
            waits = ""

    def has(self, *names: str) -> bool:
        return any(name in self.values for name in names)

    def take(self, *names: str, most: int = 1) -> list[_Word]:
        """What is given by one of these names, or else what comes next without a name."""
        for name in names:
            if self.values.get(name):
                more, self.rest = (self.rest, []) if most > 1 else ([], self.rest)
                return [*self.values[name], *more]
        found, self.rest = self.rest[:most], self.rest[most:]
        return found


def _all(words: list[_Word], none: str = _UNKNOWN) -> str:
    return " ".join(word.source or _UNKNOWN for word in words) or none


def _cmdlet(name: str, given: _Given, is_behind: bool) -> str | None:
    """How sh says it. None when it has no words for it, or when this is a program and nothing of PowerShell's own."""
    if given.has("whatif"):
        return "true"
    names = [*given.rest, *(one for place in _FILE for one in given.values.get(place, []))]
    if "-" in name and any(_NOT_FILES.match(word.text or "") for word in names):
        return "true" if name.startswith(("get-", "test-")) else f"change-windows {name}"
    if name in ("get-content", "get-childitem") and any((word.text or "").lower().startswith("env:") for word in names):
        return "env"
    if name == "remove-item":
        return f"rm -{'r' if any(one.startswith('r') for one in given.values) else ''}f -- {_all(given.take(*_FILE, most=99))}"
    if name == "select-string":
        given.take("pattern")
    if name in ("get-content", "select-string", "import-csv", "import-clixml", "get-filehash"):
        return f"cat {_all(given.take(*_FILE, most=99), '')}"
    if name == "get-childitem":
        return f"ls {_all(given.take(*_FILE, most=99), '')}"
    if name in ("set-content", "out-file", "add-content", "clear-content", "tee-object", "export-csv", "export-clixml"):
        target = _all(given.take("filepath", *_FILE))
        return f"{'cat' if is_behind else 'true'} {'>>' if name == 'add-content' or given.has('append') else '>'} {target}"
    if name in ("new-item", "mkdir"):
        return _new_item(name, given)
    if name in ("move-item", "copy-item"):
        source, target = given.take(*_FILE), given.take("destination")
        if given.rest:  # Several names, and the last one is the target.
            source, target = [*source, *target, *given.rest[:-1]], given.rest[-1:]
        return f"{'mv' if name == 'move-item' else 'cp -R'} {_all(source)} {_all(target, '.')}"
    if name == "rename-item":
        source, new = given.take(*_FILE), given.take("newname")
        if not source or not new or source[0].text is None:
            return f"mv {_UNKNOWN} {_UNKNOWN}"
        folder, slash, _ = source[0].text.rpartition("/")
        return f"mv {source[0].source} {shlex.quote(folder) + slash if slash else ''}{new[0].source}"
    if name in ("set-location", "push-location"):
        return f"cd {_all(given.take(*_FILE), '.')}"
    if name == "pop-location":
        return "cd -"
    if name == "stop-process":
        return "kill 1"
    if name in ("invoke-webrequest", "invoke-restmethod"):
        options = (("method", "-X"), ("body", "-d"), ("headers", "-H"), ("outfile", "-o"), ("infile", "-T"))
        said = [f"{short} {_all(given.values[option])}" for option, short in options if given.has(option)]
        return " ".join(["curl", *said, _all(given.take("uri"))])
    if name == "invoke-expression":
        return "sh" if is_behind and not given.rest else f"eval {_UNKNOWN}"
    if name == "start-process":
        program = _all(given.take("filepath"))
        lead = "sudo " if any((word.text or "").lower() == "runas" for word in given.values.get("verb", [])) else ""
        return f"{lead}{program} {_all([*given.values.get('argumentlist', []), *given.rest], '')}"
    if name in ("write-output", "write-host"):
        return f"echo {_all(given.rest, '')}"
    if name in ("stop-computer", "restart-computer"):
        return "shutdown now"
    if name in ("get-clipboard", "set-clipboard"):
        return "pbpaste" if name == "get-clipboard" else "pbcopy"
    if name == "send-mailmessage":
        return "mail someone"
    if _QUIET.fullmatch(name):
        return "cat" if is_behind else "true"
    return f"change-windows {name}" if _CHANGES.fullmatch(name) else None


def _new_item(name: str, given: _Given) -> str:
    kind = next((word.text or "" for word in given.values.get("itemtype", []) + given.values.get("type", [])), "").lower()
    leads, called = given.values.get("target", []) + given.values.get("value", []), given.values.get("name", [])
    place = given.take(*_FILE)
    target = f"{place[0].source}/{called[0].source}" if place and called else _all(place or called)
    if name == "mkdir" or kind == "directory":
        return f"mkdir -p {target}"
    if kind in ("symboliclink", "junction", "hardlink"):
        return f"ln -s {_all(leads)} {target}"
    return f"true > {target}" if given.has("force") else f"touch {target}"
