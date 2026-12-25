"""What becomes of each line when a file changes. It sees two versions of a text and nothing else."""

from __future__ import annotations

import re
from bisect import bisect_left
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Sequence
from difflib import SequenceMatcher
from hashlib import blake2b
from itertools import accumulate, chain
from typing import Any

type Content = str | bytes | None
# The place in the old text, the lines that went, the place in the new text, the lines that came.
type Hunk = tuple[int, list[bytes], int, list[bytes]]
# The old line that a new one comes from, counted from the start of its hunk, and whether it still says the same.
type Link = tuple[int, bool]

_SPACES = b" \t\n\r\f\v"
_MEANT = re.compile(rb"(?<=[\w\x80-\xff])\s+(?=[\w\x80-\xff]|\.[A-Za-z_-])")
# The space in the selector `.card .active` means something.
_TOKEN = re.compile(rb"[A-Za-z_$\x80-\xff][\w$\x80-\xff]*|\d[\w.]*|[^\s\w]|(?<=[\w)\]]) (?=\.[A-Za-z_-])")
_COMMENT = re.compile(rb"(?:^|\s)(?://|#|--|/?\*).*")
# Words that every program has. A line made of them can't be known again.
_COMMON = frozenset(b"""and any as assert async await begin bool break case catch char class const continue def default
del do done double elif else end enum except export extends extern false False final finally float fn for from func
function get global guard if impl implements import in include init int interface internal is lambda let long match mod
module mut namespace new nil none None not null open or override package pass private protected protocol pub public
raise ref repeat required return self Self set short some static str string String struct super switch template then
this throw throws trait true True try type typedef typeof union unsigned use using var virtual void where while with
yield""".split())  # fmt: skip
# After these, a name is a new one. After `import` it is the name of something that stands elsewhere.
_DEFINES = frozenset(b"as case catch class const def enum fn for func function let struct type typealias val var".split())
_HAS_VALUE = frozenset(b"const let type typealias val var".split())
# Words that a value follows. After any other word, a round bracket is a call.
_THEN_VALUE = frozenset(b"and assert await case del elif else for if in is not or raise return throw until while with yield".split())
# A formatter puts round brackets around a whole value: after one of these, and before one of those.
_BEFORE_WHOLE = (_THEN_VALUE | frozenset(b"= ( [ { , : ? > import".split())) - frozenset(b"and is not or".split())
_AFTER_WHOLE = frozenset(b", ) ] } : {".split())
_GOES_ON = frozenset(b"and else for if in is not or".split())
_BELONGS_ABOVE = re.compile(rb"\s*([)\]}]|</|(end|else|elif|except|finally|catch|done|fi)\b)")
# The first line of an entry where nothing is indented.
_BEGINS = re.compile(rb"\[[^\]]+\]+\s*$|#+ |- |@")
_OPENS = re.compile(rb".*[({\[:]\s*$", re.DOTALL)
_CLOSES = re.compile(rb"(?:</[\w.:-]+>|[)\]}>;,:\s]|\b(?:end|done|fi|esac)\b)+$")
# Longer texts are compared piece by piece, and after so many steps (a quarter of a second) the rest counts as different.
_LONG = 1000
_MOST_STEPS = 4_000_000
# Nobody wrote a line that is longer than this, so nobody asks for the words in it.
_LONGEST = 4000


def lines(content: Content) -> list[bytes]:
    """As Git counts them. Something that is no text has none."""
    raw = content.encode(errors="surrogateescape") if isinstance(content, str) else content
    if not raw or b"\0" in raw[:8000]:
        return []
    return raw.removesuffix(b"\n").split(b"\n")


def key(line: bytes) -> int:
    """The same for lines that differ only in their spaces. "Log in" and "Login" are not the same. Zero for an empty one."""
    bare = _MEANT.sub(b"\0", line).translate(None, _SPACES)
    return int.from_bytes(blake2b(bare, digest_size=5).digest()) if bare else 0


def telling(line: bytes) -> int:
    """How much there is in it by which it can be known again: the words that not every program has, and one more
    if it is a longer line."""
    words = list(filter(_is_word, _TOKEN.findall(line[:_LONGEST])))
    return len(_rare(words)) + (len(words) > 3)


def _rare(words: Iterable[bytes]) -> set[bytes]:
    return {word for word in words if len(word) > 2} - _COMMON


def closes(line: bytes) -> bool:
    """It only ends something that began further up."""
    return bool(_CLOSES.match(line.strip()))


def indent(line: bytes) -> int:
    line = line.expandtabs(4)
    return len(line) - len(line.lstrip())


# Which lines are new


def differences(a: Sequence[Any], b: Sequence[Any]) -> Iterator[tuple[int, int, int, int]]:
    """The ranges of both that differ."""
    i = k = 0
    for start, start_b, size in [*alike(a, b), (len(a), len(b), 0)]:
        if start > i or start_b > k:
            yield i, start, k, start_b
        i, k = start + size, start_b + size


def alike(a: Sequence[Any], b: Sequence[Any]) -> Iterator[tuple[int, int, int]]:
    """The ranges that both have, in order: where they begin and how long they are. Most changes have a long common
    beginning and end. What lies between is compared from one line that is there only once to the next, because
    the time for a comparison grows with the square."""
    low, i, k = 0, len(a), len(b)
    while low < min(i, k) and a[low] == b[low]:
        low += 1
    while min(i, k) > low and a[i - 1] == b[k - 1]:
        i, k = i - 1, k - 1
    if low:
        yield 0, 0, low
    at, at_b, left = low, low, _MOST_STEPS
    for start, start_b in [*(_anchors(a, b, low, i, k) if i - low > _LONG else ()), (i, k)]:
        if start > at and start_b > at_b:
            matcher = SequenceMatcher(None, a[at:start], b[at_b:start_b])
            # What one search costs is known before. Long ranges are found first, so the time is used for those.
            steps = [0, *accumulate(1 + len(matcher.b2j.get(x, ())) for x in a[at:start])]
            found, todo = [], [(0, start - at, 0, start_b - at_b)]
            while todo:
                x, x_end, y, y_end = todo.pop()
                left -= steps[x_end] - steps[x]
                if x == x_end or y == y_end or left < 0:
                    continue
                m, n, size = matcher.find_longest_match(x, x_end, y, y_end)
                if size:
                    found.append((at + m, at_b + n, size))
                    todo += (x, m, y, n), (m + size, x_end, n + size, y_end)
            yield from sorted(found)
        if start < i:
            yield start, start_b, 1
        at, at_b = start + 1, start_b + 1
    if i < len(a):
        yield i, k, len(a) - i


def _anchors(a: Sequence[Any], b: Sequence[Any], low: int, i: int, k: int) -> list[tuple[int, int]]:
    """What is there once on both sides, as much of it as has the same order."""
    of_a, of_b = Counter(a[low:i]), Counter(b[low:k])
    where = {x: n for n, x in enumerate(b[low:k], low)}
    pairs = [(n, where[x]) for n, x in enumerate(a[low:i], low) if of_a[x] == 1 == of_b[x]]
    ends: list[int] = []
    last: list[int] = []
    before = []
    for number, (_, n) in enumerate(pairs):
        at = bisect_left(ends, n)
        before.append(last[at - 1] if at else -1)
        ends[at : at + 1], last[at : at + 1] = [n], [number]
    found = []
    number = last[-1] if last else -1
    while number >= 0:
        found.append(pairs[number])
        number = before[number]
    return found[::-1]


def hunks(old: list[bytes], new: list[bytes]) -> list[Hunk]:
    a, b = [key(line) for line in old], [key(line) for line in new]
    found = []
    ranges = [*differences(a, b), (len(a), len(a), len(b), len(b))]
    low = 0
    for (i, j, k, end), (_, _, high, _) in zip(ranges, ranges[1:]):
        # New lines that repeat what is next to them can lie higher or lower with the same result.
        if i == j:
            by = _settled(new, b, k, end, low, high)
            i = j = i + by
            k, end = k + by, end + by
        elif k == end:
            by = _settled(old, a, i, j, i - (k - low), j + high - end)
            i, j = i + by, j + by
            k = end = k + by
        low = end
        found.append((i, old[i:j], k, new[k:end]))
    return found


def _settled(text: list[bytes], keys: Sequence[int], start: int, end: int, low: int, high: int) -> int:
    up, down = slack(keys, start, end, low, high)
    if not up and not down:
        return 0
    return min(range(down, -up - 1, -1), key=lambda by: _cost(text, start + by) + _cost(text, end + by))


def slack(keys: Sequence[int], start: int, end: int, low: int, high: int) -> tuple[int, int]:
    """How far up and down a group of lines can move without a difference in the text."""
    up = down = 0
    while start - up > low and keys[start - up - 1] == keys[end - up - 1]:
        up += 1
    while end + down < high and keys[start + down] == keys[end + down]:
        down += 1
    return up, down


def _cost(text: list[bytes], at: int) -> int:
    """How unlikely it is that something begins at this line, and that something else ends before it."""
    below = next((line for line in text[at : at + 20] if line.strip()), b"")
    above = next((line for line in reversed(text[max(0, at - 20) : at]) if line.strip()), b"")
    is_apart = at == 0 or at >= len(text) or not text[at - 1].strip()
    cost = indent(below) + (0 if is_apart else 1 if not text[at].strip() else 2)
    if _BELONGS_ABOVE.match(below):
        cost += 40
    elif not is_apart and indent(below) > indent(above):
        cost += 20
    elif _BEGINS.match(below.strip()):
        cost -= 1
    return cost


# What became of the ones that went


def _is_word(token: bytes) -> bool:
    return token.isalnum() or token[0] > 127 or token[0] in b"_$" or len(token) > 1


def _tokens(line: bytes) -> list[bytes]:
    if len(line) > _LONGEST:
        return [line.strip()]
    # In a shell script it matters which quotes are around a `$`.
    return [b'"' if token == b"'" and b"$" not in line else token for token in _TOKEN.findall(line)]


def _plain(group: list[list[bytes]], *, is_wrapped: bool) -> list[bytes]:
    """Without what a formatter puts in or takes out: a semicolon at the end, a comma before a bracket that closes,
    the brackets in `(name) => value`, and round brackets around a whole value where a line was wrapped. The comma in
    `(a,)` means something, and so do the brackets in `a and (b or c)`."""
    lines = ([token for n, token in enumerate(line, 1) if token != b";" or not (is_wrapped or n == len(line))] for line in group)
    tokens = [(token, n == len(line)) for line in lines for n, token in enumerate(line, 1)]
    found: list[bytes] = []
    opened: list[tuple[int, int]] = []
    commas = 0
    for n, ((token, is_last), (after, _)) in enumerate(zip(tokens, [*tokens[1:], (b",", True)]), 1):
        if token in (b"(", b"[", b"{"):
            opened.append((len(found), commas))
            commas = 0
        elif token in (b")", b"]", b"}") and opened:
            at, outside = opened.pop()
            before = found[at - 1] if at else b"="
            is_call = before in (b")", b"]", b">") or (_is_word(before) and before not in _THEN_VALUE)
            if found[-1] == b"," and (token != b")" or commas > 1 or is_call):
                found.pop()
                commas -= 1
            is_whole = not commas or (not opened and before in (b"=", b"import", b"in", b"return", b"yield"))
            is_end = after in _AFTER_WHOLE or (is_last and _is_word(after) and after not in _GOES_ON)
            commas = outside
            is_one = len(found) == at + 2 and [token for token, _ in tokens[n : n + 2]] == [b"=", b">"] and _is_word(found[-1])
            if token == b")" and (is_one or (is_wrapped and is_whole and is_end and before in _BEFORE_WHOLE)):
                del found[at]
                continue
        elif token == b",":
            commas += 1
        found.append(token)
    return found


def _says_the_same(old: list[list[bytes]], new: list[list[bytes]]) -> bool:
    if _plain(old, is_wrapped=False) == _plain(new, is_wrapped=False):
        return True
    return len(old) != len(new) and _plain(old, is_wrapped=True) == _plain(new, is_wrapped=True)


def _sources(old: list[list[bytes]], new: list[list[bytes]]) -> list[int]:
    """For each new line the old one that most of its words come from. Both have the same words."""
    words = iter([i for i, line in enumerate(old) for token in line if _is_word(token)])
    found = []
    for line in new:
        took = [i for token in line if _is_word(token) and (i := next(words, None)) is not None]
        found.append(max(took, key=took.count) if took else found[-1] if found else 0)
    return found


def _parts(old: list[list[bytes]], new: list[list[bytes]], shared: Counter[tuple[int, int]]) -> list[tuple[int, ...]]:
    """Lines of both sides that belong together because of the words in them: where they begin, where they
    end, and where the next ones begin."""
    a = [(token, i) for i, line in enumerate(old) for token in line if _is_word(token)]
    b = [(token, k) for k, line in enumerate(new) for token in line if _is_word(token)]
    of_old, of_new = Counter(i for _, i in a), Counter(k for _, k in b)
    for x, y, size in alike([token for token, _ in a], [token for token, _ in b]):
        shared.update((a[x + d][1], b[y + d][1]) for d in range(size))
    parts: list[list[int]] = []
    for (i, k), count in sorted(shared.items()):
        if 2 * count < min(of_old[i], of_new[k]):
            continue
        if parts and (i <= parts[-1][1] or k <= parts[-1][3]):
            parts[-1][1], parts[-1][3] = max(i, parts[-1][1]), max(k, parts[-1][3])
        else:
            parts.append([i, i, k, k])
    ends = [*((part[0], part[2]) for part in parts[1:]), (len(old), len(new))]
    return [(i, j + 1, k, end + 1, *after) for (i, j, k, end), after in zip(parts, ends)]


def match(changes: Sequence[tuple[object, Hunk]], whole: Callable[[object], tuple[list[bytes], list[bytes]]]) -> list[list[Link | None]]:
    """For each new line in each hunk, the one it was before. It says the same after a formatter, and after
    a name was changed everywhere in the file. The first of each pair names the file, and `whole` gives all of it,
    before and after. That is only asked for when it looks like a new name."""
    texts = [([_tokens(line) for line in went], [_tokens(line) for line in came]) for _, (_, went, _, came) in changes]
    renames = _renames([file for file, _ in changes], texts, whole)
    found: list[list[Link | None]] = []
    for (file, _), (old, new) in zip(changes, texts):
        links: list[Link | None] = [None] * len(new)
        found.append(links)
        if not old or not new:
            continue
        if names := renames.get(file):
            old = [[names.get(token, token) for token in line] for line in old]
        if _says_the_same(old, new):
            links[:] = [(source, True) for source in _sources(old, new)]
            continue
        shared: Counter[tuple[int, int]] = Counter()
        # The last entry gets a comma when another one follows, and loses it when that one goes.
        if len(new) > 1 and [*old[-1], b","] in new[:-1]:
            links[new.index([*old[-1], b","])] = len(old) - 1, True
        elif len(old) > 1 and [*new[-1], b","] in old[:-1]:
            links[-1] = old.index([*new[-1], b","]), True
        for i, j, k, end, after, then in _parts(old, new, shared):
            for a, b in ((after, then), (j, end)):
                if _says_the_same(old[i:a], new[k:b]):
                    links[k:b] = [(i + source, True) for source in _sources(old[i:a], new[k:b])]
                    break
        best: dict[int, tuple[int, int]] = {}
        for (i, k), count in shared.items():
            size = sum(map(_is_word, old[i])) + sum(map(_is_word, new[k]))
            if links[k] is None and 4 * count >= size and count > best.get(k, (0, 0))[0] and _rare(old[i]) & _rare(new[k]):
                best[k] = count, i
        for k, (_, i) in best.items():
            links[k] = i, False
    return found


def _renames(
    files: list[object], texts: list[tuple[list[list[bytes]], list[list[bytes]]]], whole: Callable[[object], tuple[list[bytes], list[bytes]]]
) -> dict[object, dict[bytes, bytes]]:
    """Names that are gone from a file, with the new ones that stand in their place. Somebody who uses another
    function in two lines changes what they do. So the line where the name comes from has to be among them."""
    words: dict[object, tuple[set[bytes], set[bytes]]] = defaultdict(lambda: (set(), set()))
    for file, sides in zip(files, texts):
        for known, side in zip(words[file], sides):
            known.update(*side)
    names = {file: ({w for w in old - new if _is_name(w)}, {w for w in new - old if _is_name(w)}) for file, (old, new) in words.items()}
    pairs: dict[object, set[tuple[bytes, bytes]]] = defaultdict(set)
    count: Counter[tuple[bytes, bytes]] = Counter()
    defined: set[tuple[bytes, bytes]] = set()
    for file, (old, new) in zip(files, texts):
        gone, fresh = names[file]
        if not gone or not fresh:
            continue
        places: dict[tuple[bytes, ...], list[list[bytes]]] = defaultdict(list)
        for line in reversed(new):
            if not fresh.isdisjoint(line):
                places[tuple(b"" if token in fresh else token for token in line)].append(line)
        alike = [(line, same.pop()) for line in old if not gone.isdisjoint(line)
                 and (same := places.get(tuple(b"" if token in gone else token for token in line)))]  # fmt: skip
        if not alike:
            # Maybe the lines were wrapped at the same time.
            alike = [(_plain(old, is_wrapped=True), _plain(new, is_wrapped=True))]
            if len(alike[0][0]) != len(alike[0][1]) or any(x != y and (x not in gone or y not in fresh) for x, y in zip(*alike[0])):
                continue
        for line, other in alike:
            found = [((x, y), i) for i, (x, y) in enumerate(zip(line, other)) if x != y]
            pairs[file].update(pair for pair, _ in found)
            count.update({pair for pair, _ in found} if len(alike) > 1 else [pair for pair, _ in found])
            defined.update(pair for pair, i in found if _is_defined(line, i))
    result: dict[object, dict[bytes, bytes]] = {}
    for file, some in pairs.items():
        likely = [pair for pair in some if count[pair] > 1 and pair in defined]
        if likely:
            before, after = (set(chain.from_iterable(_tokens(_COMMENT.sub(b"", line)) for line in text)) for text in whole(file))
            sure = [(x, y) for x, y in likely if x not in after and y not in before]
            olds, news = Counter(x for x, _ in sure), Counter(y for _, y in sure)
            result[file] = {x: y for x, y in sure if olds[x] == news[y] == 1}
    return result


def _is_defined(line: list[bytes], i: int) -> bool:
    before, after = line[:i], line[i + 1 : i + 3]
    if before and (before[-1] in b"=:>|" or (line[i] in _COMMON and _is_word(before[-1]) and before[-1] not in _DEFINES)):
        return False  # It is a value or a type.
    if line[i] in _DEFINES and after and _is_word(after[0]):
        return False  # It is `var` in `var name`.
    if after[:1] == [b":"]:
        return after != [b":", b"/"]  # The one in `http://` is no name.
    if after[:1] == [b"="]:  # In `user.name = it`, the name is known elsewhere.
        return after != [b"=", b"="] and (before[-1:] != [b"."] or before[-2:-1] in ([b"self"], [b"this"], [b"cls"]))
    if b"{" in before:  # What is unpacked had its name before.
        before = before[len(before) - before[::-1].index(b"{") :]
    word = next((n for n in range(len(before) - 1, -1, -1) if before[n] in _DEFINES), None)
    # In `const size = Math.floor(it)` only the first name is new.
    return word is not None and before[-1] != b"." and (before[word] not in _HAS_VALUE or b"=" not in before[word:])


def _is_name(token: bytes) -> bool:
    return _is_word(token) and not token[:1].isdigit()


type Run = tuple[list[int], list[int]]


def run_of(text: Sequence[bytes]) -> Run:
    """The keys of some lines and how telling each one is, below zero for one that opens a block."""
    return [key(line) for line in text], [-telling(line) if _OPENS.match(line) else telling(line) for line in text]


def again(gone: Sequence[Run], fresh: Sequence[Run], *, least: int = 2) -> Iterator[tuple[int, int, int, int, list[tuple[int, int]]]]:
    """Blocks of the first that turn up in the second. Gives the run, the line, the length, how telling it is, and all
    the places it can have come from. What is less telling than 2 also has to be the only one of its kind on both sides.
    A line like `if error {` only counts together with what stands in the block."""
    places: dict[int, list[tuple[int, int]]] = defaultdict(list)
    for g, (keys, _) in enumerate(gone):
        for j, value in enumerate(keys):
            if value:
                places[value].append((g, j))
    count = Counter(chain.from_iterable(keys for keys, _ in fresh))
    for f, (keys, weights) in enumerate(fresh):
        i = done = 0
        while i < len(keys):
            # A line that says nothing only counts beside others. So blocks are found by the first line that does.
            found = places.get(keys[i], []) if weights[i] else []
            most, best = max(least, 1 + (count[keys[i]] > 1 or len(found) > 1)), []
            for g, j in found[:64]:
                source, up, down, weight, opened = gone[g][0], 0, 0, 0, 0
                while i - up > done and j > up and keys[i - up - 1] == source[j - up - 1]:
                    up += 1
                while i + down < len(keys) and j + down < len(source) and keys[i + down] == source[j + down]:
                    weight += opened + max(0, weights[i + down])
                    opened = max(0, -weights[i + down])
                    down += 1
                if weight > most:
                    most, best = weight, []
                if weight == most:
                    best.append((g, j, up, down))
            if best:
                up, down = min(up for _, _, up, _ in best), min(down for _, _, _, down in best)
                yield f, i - up, up + down, most, [(g, j - up) for g, j, _, _ in best]
                done = i = i + down
            else:
                i += 1
