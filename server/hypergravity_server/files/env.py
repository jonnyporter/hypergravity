"""Names with values, as they stand in `.env`: read, and changed in one place without touching another byte.

Many programs read such files, and each a little differently. What is written here is what all of them
understand in the same way, as far as there is such a thing. Nothing in here says a value in an error.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from functools import cached_property

_HEAD = re.compile(r"[ \t]*(export[ \t]+)?([\w.-]+)([ \t]*=|:(?=[ \t]+\S))[ \t]*", re.ASCII)
_TAIL = r"(?=[ \t]*(?:#[^\n]*)?(?:\n|\Z))"
# A quote with a backslash does not end it, unless nothing else would make sense.
_IN_QUOTES = {quote: re.compile(rf"{quote}((?:\\{quote}|[^{quote}])*){quote}{_TAIL}") for quote in ("'", '"', "`")}
_COMMENT = re.compile(r"[ \t]*#[ \t]?(.*)")
_ESCAPED = re.compile(r"\\([nr\"\\$`])")
# A key that has lost its quotes. The end of its last line looks like a name.
_KEY_BEGINS, _KEY_ENDS = "-----BEGIN ", "-----END "

# A shell knows no spaces around the sign, and a comment begins only after one. A backtick begins a command, also
# between double quotes.
_HEAD_IN_SHELL = re.compile(r"[ \t]*(export[ \t]+)?([A-Za-z_]\w*)(=)", re.ASCII)
_TAIL_IN_SHELL = r"(?=(?:[ \t]+#[^\n]*|[ \t]*)(?:\n|\Z))"
_IN_QUOTES_IN_SHELL = {
    "'": re.compile(rf"'([^']*)'{_TAIL_IN_SHELL}"),
    '"': re.compile(rf'"((?:\\[\s\S]|[^"\\`])*)"{_TAIL_IN_SHELL}'),
}
_PLAIN_IN_SHELL = re.compile(rf"(?:[^\s\\'\"`;&|<>()#]|\\[^\n]|(?<!\s)#)*{_TAIL_IN_SHELL}")
_ESCAPED_IN_SHELL = re.compile(r"\\([\"\\$`\n])")

# Every program reads these as they are, also a shell.
_SAFE = re.compile(r"[A-Za-z0-9_./:@%+,=-]+")
# Between double quotes many programs put in something else for it.
_BEGINS_A_NAME = r"\$(?=[A-Za-z_{(])"
# Another name of the same file, which most programs put in here.
_REFERENCE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_NEW_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,199}", re.ASCII)
_PEM = re.compile(r"-----BEGIN [A-Z0-9 ]+-----\\n")
# Signs that come along when something is copied from a page, and that nobody sees.
_AROUND = " \t\r\n\u00a0\u200b\u200c\u200d\u2060\ufeff"

_LONGEST_NOTE = 300


class CannotWrite(ValueError):
    """There is no way to write this that is read as the same again."""


@dataclass(frozen=True)
class Entry:
    name: str
    value: str
    # Its lines in the file, the first one from 1.
    line: int
    count: int
    note: str
    # One of three, or nothing.
    quote: str
    is_exported: bool
    # Where the value stands in the text, with its quotes.
    start: int
    end: int
    raw: str = field(repr=False, default="")

    def __repr__(self) -> str:
        return f"Entry({self.name}, line {self.line})"  # A value never gets into a log or an error.


@dataclass(frozen=True)
class Env:
    entries: list[Entry]
    # Lines that say nothing to anybody, from 1.
    odd_lines: list[int]

    @cached_property
    def last(self) -> dict[str, Entry]:
        """What programs get. When a name is there twice, the last one counts."""
        return {entry.name: entry for entry in self.entries}

    def value(self, name: str) -> str | None:
        return self.last[name].value if name in self.last else None

    @property
    def names(self) -> list[str]:
        return list(self.last)

    @property
    def twice(self) -> set[str]:
        return {name for name, times in Counter(entry.name for entry in self.entries).items() if times > 1}


def is_shell(path: str) -> bool:
    """`.envrc` is a program. Lines in it that set nothing are not wrong."""
    return path.rsplit("/", 1)[-1].lower() == ".envrc"


def read(text: str, *, in_shell: bool = False) -> Env:
    entries: list[Entry] = []
    odd: list[int] = []
    notes: list[str] = []
    at, line, key_ends = 0, 1, 0
    while at < len(text):
        end = text.find("\n", at)
        end = len(text) if end < 0 else end
        if comment := _COMMENT.fullmatch(text, at, end):
            notes.append(comment[1].strip())
        elif not text[at:end].strip():
            notes = []
        else:
            entry = _entry(text, at, line, notes, in_shell=in_shell) if at >= key_ends else None
            if not in_shell and (entry is None or not _is_whole(entry)):
                odd.append(line)
            if entry is not None:
                entries.append(entry)
                end = text.find("\n", entry.end)
                end = len(text) if end < 0 else end
                line += entry.count - 1
            if text.rfind(_KEY_BEGINS, at, end) > text.rfind(_KEY_ENDS, at, end):
                ends = text.find(_KEY_ENDS, end)
                key_ends = ends if text.find(_KEY_BEGINS, end, max(end, ends)) < 0 else 0
            notes = []
        at, line = end + 1, line + 1
    return Env(entries, odd)


def _entry(text: str, at: int, line: int, notes: list[str], *, in_shell: bool) -> Entry | None:
    head = (_HEAD_IN_SHELL if in_shell else _HEAD).match(text, at)
    if head is None:
        return None
    start, quote = head.end(), text[head.end() : head.end() + 1]
    known = (_IN_QUOTES_IN_SHELL if in_shell else _IN_QUOTES).get(quote)
    if known is not None and (found := known.match(text, start)):
        end = found.end()
        value = _out_of_quotes(found[1], quote, in_shell=in_shell)
    elif in_shell:
        plain = _PLAIN_IN_SHELL.match(text, start)
        if plain is None:
            return None  # More than a value. Whoever wrote it knows what it does.
        quote, end = "", plain.end()
        value = re.sub(r"\\(.)", r"\1", plain[0])
    else:
        quote, end = "", _end_of_plain(text, start)
        value = text[start:end]
    end_of_line = text.find("\n", end)
    beside = _COMMENT.fullmatch(text, end, len(text) if end_of_line < 0 else end_of_line)
    note = _note(notes or ([beside[1]] if beside else []))
    if start == end:
        start = end = head.end(3)  # In front of the spaces, so that a comment stays one.
    raw = text[start:end]
    return Entry(head[2], value, line, raw.count("\n") + 1, note, quote, head[1] is not None, start, end, raw)


def _end_of_plain(text: str, start: int) -> int:
    """A number sign begins a comment only after a space. Not every program agrees, so ours are always in quotes."""
    end = text.find("\n", start)
    end = len(text) if end < 0 else end
    at = start
    while (sign := text.find("#", at, end)) >= 0:
        if text[sign - 1] in " \t":
            end = sign
            break
        at = sign + 1
    while end > start and text[end - 1] in " \t":
        end -= 1
    return end


def _is_whole(entry: Entry) -> bool:
    """Without quotes it cannot begin with one: somebody has forgotten the other."""
    return entry.quote != "" or entry.raw[:1] not in _IN_QUOTES


def _out_of_quotes(inside: str, quote: str, *, in_shell: bool) -> str:
    if quote == '"' and in_shell:
        return _ESCAPED_IN_SHELL.sub(lambda sign: sign[1].strip("\n"), inside)
    if quote == '"':
        return _ESCAPED.sub(lambda sign: {"n": "\n", "r": "\r"}.get(sign[1], sign[1]), inside)
    return inside.replace("\\'", "'") if quote == "'" and not in_shell else inside


def _note(lines: list[str]) -> str:
    """The comment that belongs to it. An old value that stands in there is not for showing."""
    return "\n".join(line for line in lines if line and not tells_something(line))[:_LONGEST_NOTE].strip()


def tells_something(line: str) -> bool:
    """Whether a comment could hold a value, for example an old one."""
    if re.search(r"(?:^|#)\s*[A-Z][A-Z0-9_]*\s*:\s*\S+\s*(?:#|$)", line):
        return True  # The other way to write a name with its value. `NOTE: more words` is none.
    for said in re.finditer(r"([\w.-]+)[\"'`]?\s*([=:])(?=\s*\S)", line, re.ASCII):
        if said[2] == "=" or _SECRET_WORDS.search(said[1].upper()):
            return True
    for word in re.split(r"[\s\"'`<>()\[\],]+", line):
        is_address = re.fullmatch(r"https?://[\w.-]+(:\d+)?(/[\w./-]*)?[.:]?", word, re.ASCII) is not None
        if is_address and not any(len(part) > 24 for part in word.split("/")):
            continue
        if len(word) >= 12 and re.search(r"\d", word) and re.search(r"[A-Za-z]", word):
            return True
        if re.search(r"://[^/\s]*@", word) or begins_like_a_secret(word):
            return True
    return False


# Changing


def as_given(name: str, value: str) -> str:
    """What a person has typed or pasted, without what came along by accident."""
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    whole = read(value.strip(_AROUND))
    if len(whole.entries) == 1 and whole.names == [name] and not whole.odd_lines:
        value = whole.entries[0].value  # The whole line was pasted, with the name in front.
    if _PEM.match(value.strip(_AROUND)):
        # Out of a JSON file, where each line end is written as two signs.
        value = value.replace("\\n", "\n")
    bare = value.strip(_AROUND)
    return f"{bare}\n" if "\n" in bare and value.rstrip(" \t").endswith("\n") else bare


def may_be_new(name: str) -> bool:
    return _NEW_NAME.fullmatch(name) is not None


def change(text: str, values: Mapping[str, str], remove: Iterable[str] = (), *, in_shell: bool = False) -> str:
    """Only these names are other ones afterwards. A new one comes at the end."""
    env, gone = read(text, in_shell=in_shell), set(remove)
    is_loose = any(entry.quote == "" and entry.raw and not _SAFE.fullmatch(entry.raw) for entry in env.entries)
    last = env.last
    for entry in reversed(env.entries):
        if entry.name in gone:
            begin = text.rfind("\n", 0, entry.start) + 1
            end = text.find("\n", entry.end)
            text = text[:begin] + (text[end + 1 :] if end >= 0 else "")
            if end < 0 and begin and text.endswith("\n"):
                text = text[:-1]  # The last line had no end, and now another one is the last.
        elif entry is last[entry.name] and entry.name in values and values[entry.name] != entry.value:
            new = _written(values[entry.name], entry, last, is_loose=is_loose, in_shell=in_shell)
            if text[: entry.start].rstrip(" \t").endswith(":"):
                # `NAME: value` needs the space, and something after it.
                new = (" " if text[entry.start - 1] == ":" else "") + (new or '""')
            text = text[: entry.start] + new + text[entry.end :]
    has_export = in_shell or (bool(env.entries) and all(entry.is_exported for entry in env.entries))
    for name, value in values.items():
        if name in last and name not in gone:
            continue
        new = _written(value, None, last, is_loose=is_loose, in_shell=in_shell)
        line = f"{'export ' if has_export else ''}{name}={new}"
        text += f"{line}\n" if text == "" or text.endswith("\n") else f"\n{line}"
    _prove(text, env, values, gone, in_shell=in_shell)
    return text


def _prove(text: str, before: Env, values: Mapping[str, str], gone: set[str], *, in_shell: bool) -> None:
    """What was meant is there, and all other names have the value that they had."""
    now = read(text, in_shell=in_shell)
    wanted = {name: before.value(name) for name in before.names if name not in gone} | dict(values)
    if {name: now.value(name) for name in now.names} != wanted or len(now.odd_lines) > len(before.odd_lines):
        raise CannotWrite("It would be read as something else")


def _written(value: str, old: Entry | None, names: Iterable[str], *, is_loose: bool, in_shell: bool) -> str:
    """As the old one was written, if that goes. Otherwise in the way that most programs read the same."""
    if any(ord(sign) < 32 and sign not in "\n\t" for sign in value) or "\x7f" in value:
        raise CannotWrite("It has a sign that no text has")
    if value == "":
        return old.quote * 2 if old else ""
    # What refers to other names is only put in outside of single quotes.
    referred = set(_REFERENCE.findall(value))
    bare = _REFERENCE.sub("", value) if referred and referred <= set(names) else value
    if "\n" in value and not in_shell and _fits(bare, '"', in_shell=False):
        # Older programs read one line at a time, so its line ends are written as signs. Not when it was done otherwise.
        if old is None or "\n" not in old.raw:
            return '"' + value.replace("\n", "\\n") + '"'
    kept = old.quote if old is not None else ""
    if kept == "" and _is_plain(value, is_loose=is_loose and not in_shell):
        return value
    for quote in (kept, "'", '"') if bare == value else ('"',):
        if quote and _fits(bare, quote, in_shell=in_shell):
            return f"{quote}{value}{quote}"
    if not in_shell and _is_plain(value, is_loose=True):
        return value
    signs = r"([\"\\$`])" if in_shell else rf"([\"\\]|{_BEGINS_A_NAME})"
    return '"' + re.sub(signs, r"\\\1", value) + '"'


def _is_plain(value: str, *, is_loose: bool) -> bool:
    """Whether it needs no quotes. When it is loose, the file has others that a shell would not read either."""
    if _SAFE.fullmatch(value):
        return True
    return is_loose and not re.search(r"[#\n]", value) and value[0] not in "'\"`" and value == value.strip()


def _fits(value: str, quote: str, *, in_shell: bool) -> bool:
    """In these quotes every program reads it as it stands there."""
    if quote == '"':
        return not re.search(r"[\"\\$`]" if in_shell else rf"[\"\\`]|{_BEGINS_A_NAME}", value)
    return quote not in value and "\\\\" not in value and not value.endswith("\\")


# What may be seen

_SECRET_WORDS = re.compile(
    r"PASS|PWD|SECRET|TOKEN|KEY|CRED|AUTH|PRIV|SALT|PHRASE|PINCODE|PHONE|MOBILE|SIGN|CERT|HASH|JWT|DSN|CARD|IBAN|SEED"
    r"|OTP|LOGIN|ACCESS|HOOK|MASTER|UNLOCK|ACCOUNT|BIRTH|(?<![A-Z])(PIN|TEL|PW|CODE|USER|ID|SSN|CVV|CVC|TAX)(?![A-Z])"
)
_SECRET_EVEN_AS_YES = re.compile(r"PASS|PWD|SECRET|TOKEN|PRIV|PHRASE|(?<![A-Z])PIN(?![A-Z])")
_YES_OR_NO = re.compile(r"true|false|yes|no|on|off", re.IGNORECASE)
_NUMBER = re.compile(r"-?\d{1,6}(\.\d{1,6})?")
_MODES = re.compile(r"development|production|staging|test|testing|local|debug|info|warn|warning|error|trace|silent")
_MODE_NAMES = re.compile(r"(^|_)(ENV|ENVIRONMENT|MODE|STAGE|LEVEL)$")
_THIS_MAC = re.compile(
    r"([a-z][a-z0-9+.-]{0,15}://)?(localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\])(:\d{1,5})?(/[a-z0-9_./-]{0,60})?"
)


def _is_this_mac(value: str) -> bool:
    """With a path that is too short and too plain for a key."""
    found = _THIS_MAC.fullmatch(value)
    parts = (found[4] or "").split("/") if found else []
    return found is not None and all(len(part) <= (8 if re.search(r"\d", part) else 20) for part in parts)


def in_capitals(name: str) -> str:
    """`STRIPE_KEY`, also for `stripeKey`."""
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).upper()


def is_harmless(name: str, value: str) -> bool:
    """Surely nothing that somebody else must not see. In doubt it is a secret."""
    big = in_capitals(name)
    if _YES_OR_NO.fullmatch(value):
        return not _SECRET_EVEN_AS_YES.search(big)
    if _SECRET_WORDS.search(big):
        return False
    if _MODES.fullmatch(value):
        return _MODE_NAMES.search(big) is not None
    return _NUMBER.fullmatch(value) is not None or _is_this_mac(value)


# With one of these in front, a build puts the value into what every browser and every phone gets.
_FOR_EVERYBODY = re.compile(
    r"(NEXT_PUBLIC|NUXT_PUBLIC|EXPO_PUBLIC|PUBLIC|VITE|REACT_APP|VUE_APP|NG_APP|GATSBY|PARCEL|RSBUILD_PUBLIC)_"
)
# Many services have keys that may be public. These words, or a value with one of these beginnings, are not.
_NEVER_PUBLIC = re.compile(r"SECRET|PASS(?!PORT)|PWD|PRIVATE|SERVICE_ROLE|CREDENTIAL")
_BEGINS_LIKE_A_SECRET = re.compile(
    r"[sr]k[-_][A-Za-z]|whsec_|gh[opsu]_|github_pat_|glpat-|xox[abepr]-|shpat_|npm_|AKIA|SG\.|-----BEGIN [A-Z ]*PRIVATE"
)


def begins_like_a_secret(value: str) -> bool:
    return _BEGINS_LIKE_A_SECRET.match(value) is not None


def is_public(name: str, value: str) -> bool:
    """It should be a secret, and its name gives it to everybody."""
    big = name.upper()
    if not _FOR_EVERYBODY.match(big) or _YES_OR_NO.fullmatch(value) or re.fullmatch(r"\d{1,3}", value):
        return False
    return _NEVER_PUBLIC.search(big) is not None or begins_like_a_secret(value)


_STARTS_PROGRAMS = {
    "PATH", "SHELL", "IFS", "BASH_ENV", "ZDOTDIR", "PROMPT_COMMAND", "SHELLOPTS", "BASHOPTS", "PS4", "HOME",
    "TMPDIR", "EDITOR", "VISUAL", "PAGER", "BROWSER", "NODE_OPTIONS", "NODE_PATH", "NODE_EXTRA_CA_CERTS",
    "NODE_TLS_REJECT_UNAUTHORIZED", "ELECTRON_RUN_AS_NODE", "PERL5LIB", "PERL5OPT", "PERL5DB", "PERLLIB", "RUBYOPT",
    "RUBYLIB", "RUBYSHELL", "BUNDLE_GEMFILE", "JAVA_HOME", "JAVA_OPTS", "JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS",
    "JDK_JAVA_OPTIONS", "CLASSPATH", "MAVEN_OPTS", "GRADLE_OPTS", "DOTNET_STARTUP_HOOKS", "PHPRC",
    "PHP_INI_SCAN_DIR", "GOFLAGS", "GOPROXY", "GOROOT", "GOPATH", "RUSTC", "RUSTDOC", "RUSTFLAGS", "RUSTC_WRAPPER",
    "RUSTC_WORKSPACE_WRAPPER", "LUA_INIT", "LUA_PATH", "LUA_CPATH", "ERL_FLAGS", "ERL_AFLAGS", "ERL_ZFLAGS",
    "R_PROFILE", "R_ENVIRON", "CC", "CXX", "LD", "MAKEFLAGS", "LESSOPEN", "LESSCLOSE", "HTTP_PROXY", "HTTPS_PROXY",
    "ALL_PROXY", "NO_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "CURL_HOME",
    "WGETRC", "SSH_ASKPASS", "SSH_ASKPASS_REQUIRE", "SSH_AUTH_SOCK", "SSH_SK_PROVIDER", "SUDO_ASKPASS",
    "KUBECONFIG", "DOCKER_HOST", "DOCKER_CONFIG", "AWS_CONFIG_FILE", "AWS_SHARED_CREDENTIALS_FILE", "VIMINIT",
    "EXINIT", "INPUTRC", "GCONV_PATH", "HOSTALIASES", "TERMINFO",
}  # fmt: skip
_START_PROGRAMS = re.compile(
    r"DYLD_|LD_|GIT_|NPM_CONFIG_|YARN_|PNPM_|PIP_|UV_|BUN_|CARGO_|BASH_FUNC_|CORECLR_|COR_|MALLOC_|PYTHON[A-Z]"
    r"|HYPERGRAVITY_"
)
# Such names of the same tools are what somebody needs to sign in, or say what is built.
_ONLY_TOLD = re.compile(r"(TOKEN|PASSWORD|USER|USERNAME|EMAIL|NAME|SHA|COMMIT|BRANCH|TAG|REF|REPO|REPOSITORY|URL)$")


def is_risky(name: str) -> bool:
    """It changes how programs start, which code they load, or whom they trust. That is no key."""
    big = name.upper()
    if big in _STARTS_PROGRAMS:
        return True
    is_index = big.endswith("_URL") and not big.startswith("GIT_")
    return _START_PROGRAMS.match(big) is not None and (is_index or _ONLY_TOLD.search(big) is None)
