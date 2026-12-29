"""Which files hold keys, and what everybody but the person gets to see of them: the names, and never a value.

`names_only` is what a model reads and what a diff shows. With `put_back` a model can change such a file without
having seen what is in it. `Values` is for all the rest that is kept or sent, because a program that an agent
starts can print what it likes.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from urllib.parse import quote, unquote

from . import env
from . import text as texts

EXAMPLE_WORDS = ("example", "sample", "template", "dist", "defaults", "schema")
_EXAMPLE = rf"(?!([^/]*\.)?({'|'.join(EXAMPLE_WORDS)})(\.|$))"
_LOOKS_LIKE_ENV = re.compile(rf"(^|/)(\.envrc|\.env(\.{_EXAMPLE}[^/]*)?|{_EXAMPLE}[^/]+\.env)$", re.IGNORECASE)
# Files that are nobody's business, unless the person has committed them before.
_LOOKS_SECRET = re.compile(
    r"(^|/)(id_(rsa|dsa|ecdsa|ed25519)|[^/]*\.(pem|p12|pfx|key|keystore|jks|kdbx)"
    r"|\.netrc|\.npmrc|\.pypirc|\.git-credentials|credentials(\.json)?|secrets?\.(json|ya?ml|toml))$",
    re.IGNORECASE,
)


# The same for Git, which finds them faster. What really is one is still decided above.
COULD_HOLD_KEYS = tuple(
    f":(icase,glob)**/{name}"
    for name in (
        ".env*", "*.env", "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "*.pem", "*.p12", "*.pfx", "*.key",
        "*.keystore", "*.jks", "*.kdbx", ".netrc", ".npmrc", ".pypirc", ".git-credentials", "credentials",
        "credentials.json", "secret.*", "secrets.*",
    )
)  # fmt: skip


def looks_like_env(path: str) -> bool:
    return _LOOKS_LIKE_ENV.search(path) is not None


def looks_secret(path: str) -> bool:
    return looks_like_env(path) or _LOOKS_SECRET.search(path) is not None


def hidden(what: str) -> str:
    """Stands in the place of a value, for models and for people."""
    return f"(hidden: {what})"


_HIDDEN = re.compile(r"\(hidden: ([^()\n]+)\)")
_COMMENT = re.compile(r"([ \t]*#[ \t]?)(.*)")


class CannotPutBack(ValueError):
    """It says that a value is there, but nobody knows which one."""


def seen(path: str, data: bytes, before: bytes | None = None) -> str:
    """What everybody but the person gets of a file with keys."""
    try:
        return names_only(path, texts.read(data)[0], None if before is None else texts.read(before)[0])
    except texts.NotText:
        return _shown("", "no text", None if before is None or before == data else "another")[0]


def names_only(path: str, text: str, before: str | None = None) -> str:
    """The text without its values. With `before`, a value that was another one there says so."""
    return _shown(path, text, before)[0]


def _shown(path: str, text: str, before: str | None = None) -> tuple[str, dict[str, str]]:
    """What may be seen, and what each thing that stands there instead means."""
    if not looks_like_env(path):
        what = "everything in here" if before in (None, text) else "everything in here, another one"
        return (f"{hidden(what)}\n" if text else ""), {}
    in_shell = env.is_shell(path)
    found = env.read(text, in_shell=in_shell)
    old = env.read(before, in_shell=in_shell) if before is not None else None
    lines, shown, behind = text.split("\n"), [], {}

    def instead(what: str, raw: str) -> str:
        behind[hidden(what)] = raw
        return hidden(what)

    def comment(line: str, number: int) -> str | None:
        said = _COMMENT.fullmatch(line)
        if said is None:
            return None
        tells = env.tells_something(said[2]) or _HIDDEN.search(said[2])
        return said[1] + instead(f"line {number}", said[2]) if tells else line

    entries = {entry.line: entry for entry in found.entries}
    begins = [0]
    for line in lines:
        begins.append(begins[-1] + len(line) + 1)
    seen: dict[str, int] = {}
    number = 1
    while number <= len(lines):
        line, entry = lines[number - 1], entries.get(number)
        if entry is not None:
            seen[entry.name] = times = seen.get(entry.name, 0) + 1
            name = entry.name if times == 1 else f"{entry.name}, {times}"
            is_other = old is not None and old.value(entry.name) not in (None, entry.value)
            value = instead(f"{name}, another one" if is_other else name, entry.raw) if entry.value else entry.raw
            value = f"{entry.quote}{value}{entry.quote}" if entry.value else value
            last = number + entry.count - 1
            rest = text[entry.end : begins[last] - 1]
            line = text[begins[number - 1] : entry.start] + value + (comment(rest, last) or rest)
            number = last
        elif line.strip() and (said := comment(line, number)) is not None:
            line = said
        elif line.strip():
            line = instead(f"line {number}", line)  # Nobody can say what this is.
        shown.append(line)
        number += 1
    return "\n".join(shown), behind


def put_back(path: str, changed: str, text: str) -> str:
    """What somebody has made of what `names_only` had shown of this text, with the values in their places. A value
    goes behind its own name only, never into a comment or on a line of its own."""
    behind = _shown(path, text)[1]
    lines = {stands: raw for stands, raw in behind.items() if stands.startswith("(hidden: line ")}
    # Not as a shell would read it, for which such a thing in the place of a value is none.
    seen = env.read(changed)
    if any(entry.value in behind and not entry.value.startswith((hidden(entry.name), f"(hidden: {entry.name},"))
           for entry in seen.entries):  # fmt: skip
        raise CannotPutBack
    wanted = {name: behind[entry.value] for name, entry in seen.last.items() if entry.value in behind}
    for entry in reversed(seen.entries):
        ends = changed.find("\n", entry.end) % (len(changed) + 1)
        beside = _COMMENT.fullmatch(changed, entry.end, ends)
        if beside is not None and beside[2] in lines:
            changed = changed[: beside.start(2)] + lines[beside[2]] + changed[ends:]
        if entry.value in behind:
            changed = changed[: entry.start] + behind[entry.value] + changed[entry.end :]
    whole = [lines.get(line.strip(), line) for line in changed.split("\n")]
    for at, line in enumerate(whole):
        said = _COMMENT.fullmatch(line)
        if said is not None and said[2] in lines:
            whole[at] = said[1] + lines[said[2]]
    result = "\n".join(whole)
    now = env.read(result, in_shell=env.is_shell(path))
    is_right = all((entry := now.last.get(name)) is not None and entry.raw == raw for name, raw in wanted.items())
    if not is_right or set(_HIDDEN.findall(result)) - set(_HIDDEN.findall(text)):
        raise CannotPutBack
    return result


# What programs print

# The value of such a name is taken out wherever it stands. That of others only when it looks like a secret by itself,
# because the name of a region or of a database stands in many sentences.
_NAMES_A_SECRET = re.compile(
    r"PASS(?!PORT|ENGER)|PWD|(SECRET|TOKEN|KEY|SALT|SEED|HASH)S?(?![A-Z])|CREDENTIAL|PRIVATE|PHRASE|JWT|OTP|DSN|AUTH$"
)
_A_WORD = re.compile(r"[a-z_]+|[A-Z_]+|[A-Z][a-z]+")
# A path, or an address without a password.
_A_PLACE = re.compile(r"([a-z][a-z0-9+.-]*://[\w.-]+(:\d+)?|~|\.{1,2})?(/[\w.@-]*)*", re.IGNORECASE | re.ASCII)
_HAS_A_PASSWORD = re.compile(
    r"://[^/\s:@]*:([^/\s@]+)@|[?&;](?:password|passwd|pwd|secret|token|key|api_?key|access_?token|sig)=([^&;\s]+)",
    re.IGNORECASE,
)
_SHORTEST, _SHORTEST_LINE, _LONGEST_WORD = 6, 16, 15
# So much of the beginning of a value is enough to know that it was cut off there.
_BEGINNING = 12


def _password_in(value: str) -> str:
    found = _HAS_A_PASSWORD.search(value)
    return (found[1] or found[2]) if found else ""


_DARWIN_TEMP_PREFIX = re.compile(r"(?:^|/)(?:private/)?var/folders/[A-Za-z0-9_+-]{2}/[A-Za-z0-9_+-]{20,40}/")


def _looks_random(value: str) -> bool:
    cleaned = _DARWIN_TEMP_PREFIX.sub("/", value)
    parts = re.split(r"[^A-Za-z0-9+=]+", cleaned)
    return any(len(part) >= 20 and re.search(r"\d", part) and re.search(r"[A-Za-z]", part) for part in parts)


def _is_worth_it(name: str, value: str) -> bool:
    if len(value) < _SHORTEST or env.is_harmless(name, value):
        return False
    if _A_WORD.fullmatch(value) and len(value) <= _LONGEST_WORD:
        return False
    if env.begins_like_a_secret(value) or _looks_random(value) or _password_in(value):
        return True
    return _NAMES_A_SECRET.search(env.in_capitals(name)) is not None and _A_PLACE.fullmatch(value) is None


def _pieces(value: str) -> Iterator[str]:
    """How it can stand in what a program prints, also inside of JSON, and in JSON that is itself a text in JSON."""
    pieces = [line for line in value.split("\n") if len(line) >= _SHORTEST_LINE and not line.startswith("-----")]
    if "\n" not in value:
        pieces = [value]
    password = _password_in(value)
    pieces += [one for one in (password, unquote(password)) if _is_worth_it("PASSWORD", one)]
    for piece in pieces:
        yield from (piece, quote(piece, safe=""))
        for in_ascii in (True, False):
            once = json.dumps(piece, ensure_ascii=in_ascii)
            yield from (once[1:-1], json.dumps(once, ensure_ascii=in_ascii)[3:-3])


_IN_JSON = re.compile(r'"([\w.-]+)"\s*:\s*"((?:\\.|[^"\\\n])*)"', re.ASCII)
# Start only at the first character of an assignment name. Retrying every
# suffix on long document lines without an equals sign takes quadratic time.
_QUOTED_WITH_A_NAME = re.compile(
    r'(?<![\w.-])([\w.-]+)[ \t]*=[ \t]*(?:"((?:\\.|[^"\\\n])*)"|\'((?:\\.|[^\'\\\n])*)\'|`((?:\\.|[^`\\\n])*)`)',
    re.ASCII,
)
_EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}\b", re.ASCII)
_MAYBE_WITH_A_NAME = re.compile(r"(?:([\w.-]+)=)?([^\s\"'`,;<>()=“”‘’\[\]{}=]{6,}=*)", re.ASCII)
_PRIVATE_KEY_HEADER = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----")
_QUERY_PARAM = re.compile(r"[?&;]([\w.-]+)=([^&;\s\"'`<>()]+)", re.ASCII)
_INLINE_ASSIGN = re.compile(r"(?<![\w.-])([\w.-]+)[ \t]*=[ \t]*([^\s\"'`,;<>()=“”‘’\[\]{}=]{6,}=*)", re.ASCII)
# Excludes short `sk_`/`rk_` so paths like `src/sk_utils.py` stay allowed.
_TOKEN_PREFIX_IN_TEXT = re.compile(
    r"(?<![A-Za-z0-9_-])(?:sk_live_|sk_test_|rk_live_|rk_test_|sk-|whsec_|gh[opsu]_|github_pat_|glpat-|xox[abepr]-|shpat_|npm_|AKIA|SG\.)"
    r"[^\s\"'`,;<>()=“”‘’\[\]{}=/?&:#]+",
    re.ASCII,
)
_URL_USERINFO_BEFORE = re.compile(r"://[^/\s@]*$", re.ASCII)


def _secrets_in(path: str, text: str) -> Iterator[tuple[str, str]]:
    """With their names. What only looks like one, for example an old one in a comment, has the name of the file."""
    pairs = [(entry.name, entry.value) for entry in env.read(text, in_shell=env.is_shell(path)).entries]
    for found in _IN_JSON.finditer(text):
        try:
            pairs.append((found[1], json.loads(f'"{found[2]}"', strict=False)))
        except ValueError:
            continue
    pairs += [(found[1] or "", found[2]) for found in _MAYBE_WITH_A_NAME.finditer(text)]
    for name, value in pairs:
        if _is_worth_it(name, value):
            yield name or path.rsplit("/", 1)[-1], value


def _without_plain_emails(text: str) -> str:
    def keep_if_url_userinfo(found: re.Match[str]) -> str:
        return found[0] if _URL_USERINFO_BEFORE.search(text[: found.start()]) else " "

    return _EMAIL.sub(keep_if_url_userinfo, text)


def has_secret(text: str) -> bool:
    """Whether a text holds something that looks like a secret value, ignoring email addresses."""
    if not text:
        return False
    if _PRIVATE_KEY_HEADER.search(text) is not None:
        return True
    # Scan URLs directly because `_MAYBE_WITH_A_NAME` can consume `...?api_key=` and split it from the value.
    for found in _HAS_A_PASSWORD.finditer(text):
        if _is_worth_it("PASSWORD", (found[1] or found[2]).rstrip("\"'")):
            return True
    for found in _TOKEN_PREFIX_IN_TEXT.finditer(text):
        if _is_worth_it("", found[0]):
            return True
    scrubbed = _without_plain_emails(text)
    if next(_secrets_in("", scrubbed), None) is not None:
        return True
    for pattern in (_QUERY_PARAM, _INLINE_ASSIGN):
        for found in pattern.finditer(scrubbed):
            if _is_worth_it(found[1], found[2]):
                return True
    for found in _QUOTED_WITH_A_NAME.finditer(scrubbed):
        group = next(i for i in (2, 3, 4) if found[i] is not None)
        if _is_worth_it(found[1], found[group]):
            return True
    return False


def without_secrets(text: str) -> str:
    """What looks like one goes, also when it stands in no file. For a title, and so for the name of a branch."""

    def instead_json(found: re.Match[str]) -> str:
        try:
            value = json.loads(f'"{found[2]}"', strict=False)
        except ValueError:
            value = found[2]
        if not _is_worth_it(found[1], value):
            return found[0]
        start, end = found.start(2) - found.start(0), found.end(2) - found.start(0)
        return found[0][:start] + "..." + found[0][end:]

    def instead_quoted(found: re.Match[str]) -> str:
        group = next(i for i in (2, 3, 4) if found[i] is not None)
        if not _is_worth_it(found[1], found[group]):
            return found[0]
        start, end = found.start(group) - found.start(0), found.end(group) - found.start(0)
        return found[0][:start] + "..." + found[0][end:]

    def instead(found: re.Match[str]) -> str:
        return found[0][: -len(found[2])] + "..." if _is_worth_it(found[1] or "", found[2]) else found[0]

    text = re.sub(r"hg_widget_[A-Za-z0-9_-]{43}", "...", text)
    text = _IN_JSON.sub(instead_json, text)
    text = _QUOTED_WITH_A_NAME.sub(instead_quoted, text)
    text = _MAYBE_WITH_A_NAME.sub(instead, text)
    return _EMAIL.sub("...", text)


def brings_keys(path: str, before: bytes, after: bytes) -> bool:
    """Whether a file that Git has already now holds a secret that it did not hold."""

    def secrets(data: bytes) -> set[str]:
        try:
            return {value for _, value in _secrets_in(path, texts.read(data)[0])}
        except texts.NotText:
            return {data.hex()} if data else set()

    return bool(secrets(after) - secrets(before))


def _places(text: str, part: str) -> Iterator[int]:
    at = text.find(part)
    while at >= 0:
        yield at
        at = text.find(part, at + 1)


class Values:
    """The secrets of a project, to be taken out of a text."""

    def __init__(self) -> None:
        self._names: dict[str, str] = {}
        self._longest_first: list[str] = []

    def learn(self, path: str, text: str) -> None:
        """What is in a file with keys. An old value stays known, because somebody may still say it."""
        before = len(self._names)
        for name, value in _secrets_in(path, text):
            for piece in _pieces(value):
                self._names.setdefault(piece, name)
        if len(self._names) > before:
            self._longest_first = sorted(self._names, key=len, reverse=True)

    def remember(self, name: str, secret: str) -> None:
        """A known key needs no guessing from its length or spelling."""
        for piece in _pieces(secret):
            if piece:
                self._names.setdefault(piece, name)
        self._longest_first = sorted(self._names, key=len, reverse=True)

    def merge(self, other: Values) -> None:
        """Add secrets from another `Values` set, keeping existing names on conflict."""
        if other is self or not other._names:
            return
        before = len(self._names)
        for piece, name in dict(other._names).items():
            self._names.setdefault(piece, name)
        if len(self._names) > before:
            self._longest_first = sorted(self._names, key=len, reverse=True)

    def out_of(self, text: str, *, only_whole: bool = False) -> str:
        """Also when somebody has cut off the beginning or the end of one, as long as half of it is there."""
        spans: list[tuple[int, int, bool, str]] = []
        for piece in self._longest_first:
            size, half = len(piece), len(piece)
            if not only_whole:
                half = min(size, max(_BEGINNING, (size + 1) // 2))
            for at in _places(text, piece[:half]):
                same = len(os.path.commonprefix([text[at : at + size], piece]))
                spans.append((at, -(at + same), same < size, piece))
            for at in _places(text, piece[-half:]) if half < size else ():
                end = at + half
                same = len(os.path.commonprefix([text[max(0, end - size) : end][::-1], piece[::-1]]))
                spans.append((end - same, -end, same < size, piece))
        said, at = [], 0
        for begin, end, _, piece in sorted(spans):
            if -end > at:
                said += [text[at : max(at, begin)], hidden(self._names[piece])]
                at = -end
        return "".join([*said, text[at:]]) if said else text

    def begins_at(self, text: str) -> tuple[int, str]:
        """Where at the end of a text a value could begin whose rest is still to come, and the name of it."""
        firsts = {piece[0] for piece in self._longest_first}
        longest = len(self._longest_first[0]) if self._longest_first else 0
        for at in range(max(0, len(text) - longest + 1), len(text)):
            if text[at] in firsts:
                end = text[at:]
                if piece := next((piece for piece in self._longest_first if piece.startswith(end)), None):
                    return at, self._names[piece]
        return len(text), ""


class Stream:
    """Takes values out of a text that comes in pieces."""

    def __init__(self, values: Values) -> None:
        self._values = values
        self._kept, self._name = "", ""
        # Remaining suffixes of secrets whose prefix was masked by `flush_idle`.
        self._masked_tails: tuple[str, ...] = ()
        self._tail_kept = ""
        self._after_line = False

    def _consume_masked_tail(self, piece: str) -> str:
        if not self._masked_tails:
            return piece
        combined = self._tail_kept + piece
        narrowed = tuple(tail for tail in self._masked_tails if tail.startswith(combined))
        # Hold while a longer secret remainder could still arrive.
        if any(len(tail) > len(combined) for tail in narrowed):
            self._masked_tails = narrowed
            self._tail_kept = combined
            return ""
        exact = [tail for tail in self._masked_tails if combined.startswith(tail)]
        prefix_len = max((len(os.path.commonprefix([combined, tail])) for tail in self._masked_tails), default=0)
        self._tail_kept = ""
        if not exact and prefix_len < _SHORTEST and not self._after_line:
            # A diagnostic on stderr can split a value on stdout. Keep looking through one line.
            self._masked_tails = tuple(t for t in self._masked_tails if len(t) >= _BEGINNING)
            if self._masked_tails:
                line, end, rest = combined.partition("\n")
                if not end:
                    return combined
                self._after_line = True
                return line + end + (self._consume_masked_tail(rest) if rest else "")
        self._masked_tails = ()
        strip = max(
            max((len(tail) for tail in exact), default=0),
            prefix_len if prefix_len >= _SHORTEST else 0,
        )
        return combined[strip:] if strip else combined

    def next(self, piece: str) -> str:
        """What can be said now. What could be the beginning of a value waits for the next piece."""
        if not piece:
            return ""
        piece = self._consume_masked_tail(piece)
        if not piece:
            return ""
        text = self._values.out_of(self._kept + piece, only_whole=True)
        at, self._name = self._values.begins_at(text)
        self._kept = text[at:]
        return self._values.out_of(text[:at])

    def flush_idle(self) -> str:
        """Flush buffered text after an idle pause: short prefixes echo, long ones mask."""
        if not self._kept:
            if self._tail_kept:
                cut = len(self._tail_kept)
                self._masked_tails = tuple(tail[cut:] for tail in self._masked_tails if len(tail) > cut)
                self._tail_kept = ""
            return ""
        kept, name = self._kept, self._name
        self._kept, self._name = "", ""
        if len(kept) >= _BEGINNING:
            self._after_line = False
            self._masked_tails = tuple(
                piece[len(kept) :]
                for piece in self._values._longest_first
                if piece.startswith(kept) and len(piece) > len(kept)
            )
            self._tail_kept = ""
            return hidden(name)
        return kept

    def rest(self) -> str:
        kept, name = self._kept, self._name
        self._kept, self._name = "", ""
        self._masked_tails = ()
        self._tail_kept = ""
        return hidden(name) if len(kept) >= _BEGINNING else kept
