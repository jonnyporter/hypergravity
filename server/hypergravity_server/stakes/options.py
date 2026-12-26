"""Splits the arguments of a program into options and the rest, by a short description of its options.

A description is a line of words, such as "* -o> --output> -k= --pre!". The sign at the end says what an option takes:
nothing: a switch   =  a value   ?  a value only when it is glued on   <  a file to read   >  a file to write
@  a folder to work in   ~  a switch that makes the program change the files it is given   !  it can do anything
A star allows every other option as a harmless switch. Without a star an unknown option is unclear."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import cache

from .files import Arg, Files
from .shell import Unclear

_SIGNS = "=?<>@~!"


# An option that isn't in the description, but sounds as if it starts something or writes somewhere.
_RISKY = re.compile(r"exec|command|cmd|pager|editor|shell|program|script|hook|plugin|preload|require|eval|upload|delete|remove|output|outfile|out-|write-|save-")


@dataclass
class Spec:
    kinds: dict[str, str]
    is_open: bool  # other options are harmless
    is_long: bool = False  # -name is one option, not four

    @property
    def is_safe(self) -> bool:
        """Whether no option at all can do harm, so that it does not matter if something unknown is one."""
        return self.is_open and not any(kind in ">~!@" for kind in self.kinds.values() if kind)


@cache
def spec(text: str, is_long: bool = False) -> Spec:
    kinds: dict[str, str] = {}
    for word in text.split():
        if word != "*":
            kind = word[-1] if word[-1] in _SIGNS else ""
            name = word[: len(word) - len(kind)]
            letters = [] if is_long or len(name) < 3 or not re.fullmatch(r"-[A-Za-z0-9#%@]+", name) else [f"-{letter}" for letter in name[1:]]
            for one in letters[:-1] if kind else letters:  # -qb= is -q, and -b with a value
                kinds.setdefault(one, "")
            kinds[letters[-1] if kind and letters else name] = kind
    return Spec(kinds, "*" in text.split(), is_long)


@dataclass
class Given:
    """What a program was given."""

    options: list[tuple[str, Arg | None]] = field(default_factory=list)
    rest: list[Arg] = field(default_factory=list)
    kinds: dict[str, str] = field(default_factory=dict)
    after: list[Arg] = field(default_factory=list)  # what stands behind --

    def has(self, *names: str) -> bool:
        return any(name in names for name, _ in self.options)

    def value(self, *names: str) -> Arg | None:
        return next((value for name, value in reversed(self.options) if name in names), None)

    def values(self, *names: str) -> list[Arg]:
        return [value for name, value in self.options if name in names and value is not None]


def split(args: list[Arg], of: Spec, files: Files | None = None, folder: object = None, *, stops: bool = False) -> Given:
    """`stops`: the first word that is no option begins another command, so nothing behind it belongs to this one."""
    given, index = Given(kinds=of.kinds), 0
    while index < len(args):
        arg = args[index]
        index += 1
        if arg.glob and arg.glob[0] in "*?[" and not of.is_safe:
            names = files.matches(arg, folder) if files else None  # type: ignore[arg-type]
            if names is None or any(name.startswith("-") for name in names):
                raise Unclear("unknown_value", arg)
        if not arg.startswith("-") or arg == "-" and arg.known:
            if arg.may_be_option and not of.is_safe:
                raise Unclear("unknown_value", arg)
            given.rest.append(arg)
            if stops:
                given.rest.extend(args[index:])
                break
            continue
        if arg == "--" and arg.known:
            given.after = args[index:]
            given.rest.extend(given.after)
            break
        name, has_value, _ = arg.partition("=")
        if arg.startswith("--") or of.is_long:
            kind, length = of.kinds.get(name), len(name)
            if kind is None and arg.startswith("--") and not of.is_long:  # Many programs take the beginning of a long name.
                longer = {k: v for k, v in of.kinds.items() if len(name) > 2 and k.startswith(name)}
                risky = [k for k, v in longer.items() if v in ("!", ">", "~", "@")]
                name = risky[0] if risky else name
                kind = longer[name] if risky else None
            if kind is None:
                if not of.is_open or _RISKY.search(name):
                    raise Unclear("unknown_option", arg)
                kind = ""
            if not arg.known and not has_value:
                if of.is_safe:
                    continue
                raise Unclear("unknown_value", arg)
            if kind == "!":
                raise Unclear("unknown_option", name)
            if has_value and not kind and not of.is_open:  # A switch that is given a value means something else.
                raise Unclear("unknown_option", arg)
            value = arg.rest(length + 1) if has_value else None
            if value is None and kind in ("=", "<", ">", "@") and kind:
                if index >= len(args):
                    break
                value, index = args[index], index + 1
            given.options.append((name, value))
            continue
        at = 1
        while at < len(arg):
            name = "-" + arg[at]
            at += 1
            kind = of.kinds.get(name)
            if kind is None:
                if not of.is_open:
                    raise Unclear("unknown_option", arg)
                kind = ""
            if kind == "!":
                raise Unclear("unknown_option", name)
            if kind in ("=", "<", ">", "@", "?") and kind:
                value = arg.rest(at) if at < len(arg) or not arg.known else None
                if value is None and kind != "?":
                    if index >= len(args):
                        break
                    value, index = args[index], index + 1
                given.options.append((name, value))
                break
            given.options.append((name, None))
        else:
            if not arg.known and not of.is_safe:
                raise Unclear("unknown_value", arg)
    return given
