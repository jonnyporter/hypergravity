"""What becomes of each line when a file changes. It sees two versions of a text and nothing else."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator, Sequence
from difflib import SequenceMatcher
from hashlib import blake2b
from itertools import chain

type Content = str | bytes | None
# The place in the old text, the lines that went, the place in the new text, the lines that came.
type Hunk = tuple[int, list[bytes], int, list[bytes]]
# The old line that a new one comes from, counted from the start of its hunk, and whether it still says the same.
type Link = tuple[int, bool]

_SPACES = b" \t\n\r\f\v"
_TOKEN = re.compile(rb"[A-Za-z_$\x80-\xff][\w$\x80-\xff]*|\d[\w.]*|[^\s\w]")
# Words that every program has. A line made of them can't be known again.
_COMMON = frozenset(b"""and any as assert async await begin bool break case catch char class const continue def default
del do done double elif else end enum except export extends extern false False final finally float fn for from func
function get global guard if impl implements import in include init int interface internal is lambda let long match mod
module mut namespace new nil none None not null open or override package pass private protected protocol pub public
raise ref repeat required return self Self set short some static str string String struct super switch template then
this throw throws trait true True try type typedef typeof union unsigned use using var virtual void where while with
yield""".split())  # fmt: skip
# After these, a name is a new one.
_DEFINES = frozenset(b"as case catch class const def enum fn for func function import let struct type typealias val var".split())
_BELONGS_ABOVE = re.compile(rb"\s*([)\]}]|</|(end|else|elif|except|finally|catch|done|fi)\b)")
_CLOSES = re.compile(rb"\s*(</[\w.:-]+>|[)\]}>;,:]|\b(end|done|fi|esac)\b|\s)+$")
# Two texts with more pairs of words than this are not compared word by word.
_MOST_PAIRS = 30_000_000


def lines(content: Content) -> list[bytes]:
    """As Git counts them. Something that is no text has none."""
    raw = content.encode(errors="surrogateescape") if isinstance(content, str) else content
    if not raw or b"\0" in raw[:8000]:
        return []
    return raw.removesuffix(b"\n").split(b"\n")


def key(line: bytes) -> int:
    """The same for lines that differ only in spaces, as for `git diff -w`. Zero for an empty one."""
    bare = line.translate(None, _SPACES)
    return int.from_bytes(blake2b(bare, digest_size=5).digest()) if bare else 0


def telling(line: bytes) -> int:
    """How much there is in it by which it can be known again: the words that not every program has, and one more
    if it is a longer line."""
    words = list(filter(_is_word, _TOKEN.findall(line)))
    return sum(len(word) > 2 for word in set(words) - _COMMON) + (len(words) > 3)


def closes(line: bytes) -> bool:
    """It only ends something that began further up."""
    return bool(_CLOSES.match(line))


def indent(line: bytes) -> int:
    line = line.expandtabs(4)
    return len(line) - len(line.lstrip())


# Which lines are new


def differences(a: Sequence[int], b: Sequence[int]) -> Iterator[tuple[int, int, int, int]]:
    """The ranges of both that differ. Most changes have a long common beginning and end."""
    start, i, k = 0, len(a), len(b)
    while start < min(i, k) and a[start] == b[start]:
        start += 1
    while min(i, k) > start and a[i - 1] == b[k - 1]:
        i, k = i - 1, k - 1
    if start == i or start == k:
        if i != k:
            yield start, i, start, k
        return
    for tag, i1, i2, k1, k2 in SequenceMatcher(None, a[start:i], b[start:k]).get_opcodes():
        if tag != "equal":
            yield start + i1, start + i2, start + k1, start + k2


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
    return cost


# What became of the ones that went


def _is_word(token: bytes) -> bool:
    return token.isalnum() or token[0] > 127 or token[0] in b"_$" or len(token) > 1


def _tokens(line: bytes) -> list[bytes]:
    return [b'"' if token in (b"'", b"`") else token for token in _TOKEN.findall(line)]


def _plain(group: list[list[bytes]], *, is_wrapped: bool) -> list[bytes]:
    """Without what a formatter puts in or takes out: a comma before a bracket that closes, a semicolon,
    and round brackets where a line was wrapped."""
    found: list[bytes] = []
    for token in chain.from_iterable(group):
        if token in (b")", b"]", b"}") and found and found[-1] == b",":
            found.pop()
        if token != b";" and not (is_wrapped and token in (b"(", b")")):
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
    if not a or not b or len(a) * len(b) > _MOST_PAIRS:
        return []
    of_old, of_new = Counter(i for _, i in a), Counter(k for _, k in b)
    matcher = SequenceMatcher(None, [token for token, _ in a], [token for token, _ in b], len(a) > 2000)
    for x, y, size in matcher.get_matching_blocks():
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
        for i, j, k, end, after, then in _parts(old, new, shared):
            for a, b in ((after, then), (j, end)):
                if _says_the_same(old[i:a], new[k:b]):
                    links[k:b] = [(i + source, True) for source in _sources(old[i:a], new[k:b])]
                    break
        best: dict[int, tuple[int, int]] = {}
        for (i, k), count in shared.items():
            size = sum(map(_is_word, old[i])) + sum(map(_is_word, new[k]))
            if links[k] is None and 4 * count >= size and count > best.get(k, (0, 0))[0]:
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
            before, after = (set(chain.from_iterable(map(_tokens, text))) for text in whole(file))
            sure = [(x, y) for x, y in likely if x not in after and y not in before]
            olds, news = Counter(x for x, _ in sure), Counter(y for _, y in sure)
            result[file] = {x: y for x, y in sure if olds[x] == news[y] == 1}
    return result


def _is_defined(line: list[bytes], i: int) -> bool:
    after = line[i + 1 : i + 3]
    return not _DEFINES.isdisjoint(line[:i]) or after[:1] == [b":"] or (after[:1] == [b"="] and after != [b"=", b"="])


def _is_name(token: bytes) -> bool:
    return _is_word(token) and not token[:1].isdigit() and token not in _COMMON


type Run = tuple[list[int], list[int]]


def again(gone: Sequence[Run], fresh: Sequence[Run]) -> Iterator[tuple[int, int, int, int, list[tuple[int, int]]]]:
    """Blocks of the first that turn up in the second. Each run is the keys of its lines and how telling they
    are. Gives the run, the line, the length, how telling it is, and all the places it can have come from."""
    places: dict[int, list[tuple[int, int]]] = defaultdict(list)
    for g, (keys, _) in enumerate(gone):
        for j, value in enumerate(keys):
            if value:
                places[value].append((g, j))
    for f, (keys, weights) in enumerate(fresh):
        i = 0
        while i < len(keys):
            most, size, best = 0, 0, []
            for g, j in places.get(keys[i], ())[:64]:
                source, length, weight = gone[g][0], 0, 0
                while i + length < len(keys) and j + length < len(source) and keys[i + length] == source[j + length]:
                    weight += weights[i + length]
                    length += 1
                if weight > most:
                    most, size, best = weight, length, []
                if weight == most:
                    best.append((g, j))
                    size = min(size, length)
            if most > 1:
                yield f, i, size, most, best
                i += size
            else:
                i += 1
