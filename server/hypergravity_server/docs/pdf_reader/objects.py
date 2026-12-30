"""The parts a PDF is made of: names, numbers, lists, streams, and the list of where each of them is.

A file is never trusted. Everything it can make large has a limit, and what cannot be read counts as not there.
"""

from __future__ import annotations

import base64
import re
import zlib
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

_MOST_IN_STREAM = 64 * 1024 * 1024
_MOST_IN_ALL = 512 * 1024 * 1024
_MOST_OBJECTS = 2_000_000
_MOST_PAGES = 100_000
_DEEPEST = 64


class Unreadable(Exception):
    """Not a PDF, or one that is too broken."""


class Locked(Exception):
    """Encrypted, with or without a password."""


class TooLarge(Exception):
    """More than anybody would want to read."""


class Name(str):
    """`/Type`, without the slash."""

    __slots__ = ()


class Word(bytes):
    """Something that is no value, such as `obj` or `Tj`."""

    __slots__ = ()


@dataclass(frozen=True)
class Ref:
    number: int


@dataclass
class Stream:
    about: dict[str, Any]
    raw: bytes
    owner: Document | None = None
    _data: bytes | None = None

    def data(self) -> bytes:
        if self._data is None:
            self._data = _unpacked(self)
        return self._data


END = object()
_TOKEN = re.compile(
    rb"(?:[\0\t\n\f\r ]|%[^\r\n]*)*"
    rb"(?:(?P<number>[+-]*(?:\d+\.?\d*|\.\d+)(?=[\0\t\n\f\r ()<>\[\]{}/%]|$))"
    rb"|/(?P<name>[^\0\t\n\f\r ()<>\[\]{}/%]*)"
    rb"|(?P<open><<|\[)|(?P<close>>>|\])|(?P<text>\()|<(?P<hex>[0-9A-Fa-f\0\t\n\f\r ]*)>"
    rb"|(?P<word>[^\0\t\n\f\r ()<>\[\]{}/%]+)|(?P<other>.))",
    re.DOTALL,
)
_REF = re.compile(rb"[\0\t\n\f\r ]+(\d+)[\0\t\n\f\r ]+R(?![^\0\t\n\f\r ()<>\[\]{}/%])")
_CODE = re.compile(rb"#([0-9A-Fa-f]{2})")
_NO_HEX = re.compile(rb"[^0-9A-Fa-f]")
_IN_TEXT = re.compile(rb"[()\\]")
_OCTAL = re.compile(rb"[0-7]{1,3}")
_STREAM = re.compile(rb"[\0\t\n\f\r ]*stream(\r\n|\n|\r)?")
_ENDS = re.compile(rb"\s*endstream")
_OBJECT = re.compile(rb"(?<![0-9])(\d{1,10})[\0\t\n\f\r ]+\d{1,5}[\0\t\n\f\r ]+obj\b")
_LIST = re.compile(rb"startxref\s*(\d+)")
_ESCAPED = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f"}
_KNOWN_WORDS = {b"true": True, b"false": False, b"null": None}


def is_word(value: Any, *words: bytes) -> bool:
    """A text in a file can have the same letters as a word."""
    return type(value) is Word and value in words


def _from_hex(digits: bytes) -> bytes:
    digits = _NO_HEX.sub(b"", digits)
    return bytes.fromhex((digits + b"0" * (len(digits) % 2)).decode())


class Reader:
    """Reads one value after the other."""

    def __init__(self, data: bytes, at: int = 0) -> None:
        self.data, self.at = data, at

    def value(self, deep: int = 0) -> Any:
        """The next value, a `Word`, or `END`."""
        found = _TOKEN.match(self.data, self.at)
        if found is None:
            self.at = len(self.data)
            return END
        self.at = found.end()
        kind = found.lastgroup
        if kind == "number":
            return self._number(found["number"])
        if kind == "name":
            return Name(_CODE.sub(lambda code: bytes([int(code[1], 16)]), found["name"]).decode("utf-8", "replace"))
        if kind == "text":
            return self._text()
        if kind == "hex":
            return _from_hex(found["hex"])
        if kind == "open":
            return self._group(found["open"] == b"<<", deep)
        word = Word(found["close"] or found["word"] or found["other"])
        return _KNOWN_WORDS.get(bytes(word), word)

    def values(self) -> Iterator[Any]:
        while (one := self.value()) is not END:
            yield one

    def _number(self, digits: bytes) -> Any:
        if digits.isdigit():
            if ref := _REF.match(self.data, self.at):
                self.at = ref.end()
                return Ref(int(digits[:12]))
            return int(digits[:20])
        value = float(digits.lstrip(b"+-"))
        return -value if digits.count(b"-") % 2 else value

    def _text(self) -> bytes:
        parts, deep, start = [], 1, self.at
        while found := _IN_TEXT.search(self.data, self.at):
            here = found.start()
            self.at = here + 1
            if found[0] == b"\\":
                parts += [self.data[start:here], self._escaped()]
                start = self.at
                continue
            deep += 1 if found[0] == b"(" else -1
            if not deep:
                return b"".join([*parts, self.data[start:here]])
        self.at = len(self.data)
        return b"".join([*parts, self.data[start:]])

    def _escaped(self) -> bytes:
        if octal := _OCTAL.match(self.data, self.at):
            self.at = octal.end()
            return bytes([int(octal[0], 8) & 255])
        one = self.data[self.at : self.at + 1]
        self.at += 1
        if one == b"\r" and self.data[self.at : self.at + 1] == b"\n":
            self.at += 1
        return b"" if one in (b"\r", b"\n") else _ESCAPED.get(one, one)

    def _group(self, is_dict: bool, deep: int) -> Any:
        if deep > _DEEPEST:
            raise Unreadable
        inside: list[Any] = []
        while True:
            one = self.value(deep + 1)
            if one is END or is_word(one, b">>", b"]"):
                break
            if is_word(one, b"endobj", b"stream"):
                # Somebody forgot to end it.
                self.at -= len(one)
                break
            inside.append(one)
        if not is_dict:
            return inside
        return {str(key): value for key, value in zip(inside[::2], inside[1::2], strict=False) if isinstance(key, Name)}


# --- Streams ----------------------------------------------------------------------------------


def _unpacked(stream: Stream) -> bytes:
    owner = stream.owner
    look = owner.look if owner else lambda value: value
    filters, given = look(stream.about.get("Filter")), look(stream.about.get("DecodeParms"))
    names = filters if isinstance(filters, list) else [] if filters is None else [filters]
    options = given if isinstance(given, list) else [given]
    data = stream.raw
    for number, name in enumerate(names):
        option = look(options[number]) if number < len(options) else None
        data = _through(str(look(name)), data, option if isinstance(option, dict) else {}, look)
    if owner:
        owner.unpacked += len(data)
        if owner.unpacked > _MOST_IN_ALL:
            raise TooLarge
    return data


def _through(name: str, data: bytes, option: dict[str, Any], look: Any) -> bytes:
    if name in ("FlateDecode", "Fl"):
        data = _inflated(data)
    elif name in ("LZWDecode", "LZW"):
        data = _from_lzw(data, look(option.get("EarlyChange", 1)) != 0)
    elif name in ("ASCIIHexDecode", "AHx"):
        return _from_hex(data.split(b">")[0])
    elif name in ("ASCII85Decode", "A85"):
        try:
            return base64.a85decode(data.split(b"~>")[0].strip().removeprefix(b"<~"), ignorechars=b"\0\t\n\f\r ")
        except ValueError:
            return b""
    elif name in ("RunLengthDecode", "RL"):
        return _from_runs(data)
    else:
        # A picture, which has no text for us.
        return b""
    usual = {"Predictor": 1, "Colors": 1, "BitsPerComponent": 8, "Columns": 1}
    numbers = [look(option.get(key, number)) for key, number in usual.items()]
    if numbers[0] != 1 and all(isinstance(one, int) and 0 < one < 1 << 20 for one in numbers):
        return _unpredicted(data, *numbers)
    return data


def _inflated(data: bytes) -> bytes:
    for wrapped in (zlib.MAX_WBITS, -zlib.MAX_WBITS):
        machine, parts, size, rest = zlib.decompressobj(wrapped), [], 0, data
        try:
            while rest and not machine.eof:
                part = machine.decompress(rest, 1 << 20)
                rest = machine.unconsumed_tail
                size += len(part)
                if size > _MOST_IN_STREAM:
                    raise TooLarge
                parts.append(part)
        except zlib.error:
            # What came before the broken part is still good.
            pass
        if size:
            return b"".join(parts)
    return b""


def _from_runs(data: bytes) -> bytes:
    out, at = bytearray(), 0
    while at < len(data) and data[at] != 128 and len(out) < _MOST_IN_STREAM:
        count = data[at]
        if count < 128:
            out += data[at + 1 : at + 2 + count]
            at += 2 + count
        else:
            out += data[at + 1 : at + 2] * (257 - count)
            at += 2
    return bytes(out)


def _from_lzw(data: bytes, is_early: bool) -> bytes:
    out, table = bytearray(), [bytes([one]) for one in range(256)] + [b"", b""]
    held = bits = 0
    width, before = 9, b""
    for byte in data:
        held, bits = held << 8 | byte, bits + 8
        if bits < width:
            continue
        bits -= width
        code = held >> bits
        held &= (1 << bits) - 1
        if code == 257:
            break
        if code == 256:
            del table[258:]
            width, before = 9, b""
            continue
        if code < len(table):
            entry = table[code]
        elif before:
            entry = before + before[:1]
        else:
            break
        out += entry
        if len(out) > _MOST_IN_STREAM:
            raise TooLarge
        if before and len(table) < 4096:
            table.append(before + entry[:1])
        before = entry
        width = min(12, max(9, (len(table) + is_early).bit_length()))
    return bytes(out)


def _unpredicted(data: bytes, predictor: int, colors: int, bits: int, columns: int) -> bytes:
    """Tables are packed as the difference to the row above, as pictures are."""
    size, step = (colors * bits * columns + 7) // 8, max(1, colors * bits // 8)
    out = bytearray()
    if predictor == 2:
        if bits != 8:
            return data
        for start in range(0, len(data), size):
            row = bytearray(data[start : start + size])
            for at in range(step, len(row)):
                row[at] = row[at] + row[at - step] & 255
            out += row
        return bytes(out)
    above = bytearray(size)
    for start in range(0, len(data), size + 1):
        kind, row = data[start], bytearray(data[start + 1 : start + 1 + size])
        row += bytes(size - len(row))
        if kind == 1:
            for at in range(step, size):
                row[at] = row[at] + row[at - step] & 255
        elif kind == 2:
            row = bytearray(one + up & 255 for one, up in zip(row, above, strict=True))
        elif kind == 3:
            for at in range(size):
                left = row[at - step] if at >= step else 0
                row[at] = row[at] + (left + above[at]) // 2 & 255
        elif kind == 4:
            for at in range(size):
                left, corner = (row[at - step], above[at - step]) if at >= step else (0, 0)
                row[at] = row[at] + _nearest(left, above[at], corner) & 255
        out += row
        above = row
    return bytes(out)


def _nearest(left: int, up: int, corner: int) -> int:
    guess = left + up - corner
    far_left, far_up, far_corner = abs(guess - left), abs(guess - up), abs(guess - corner)
    if far_left <= far_up and far_left <= far_corner:
        return left
    return up if far_up <= far_corner else corner


# --- The whole file ---------------------------------------------------------------------------


@dataclass
class Document:
    data: bytes
    unpacked: int = 0
    about: dict[str, Any] = field(default_factory=dict)
    # Where each object is: in which other object, or -1, and the place in it.
    _places: dict[int, tuple[int, int]] = field(default_factory=dict)
    _known: dict[int, Any] = field(default_factory=dict)
    _packs: dict[int, dict[int, Any]] = field(default_factory=dict)
    _asked: set[int] = field(default_factory=set)

    @classmethod
    def read(cls, data: bytes) -> Document:
        start = data[:1024].find(b"%PDF-")
        if start < 0:
            raise Unreadable
        whole = cls(data[start:])
        try:
            whole._follow_lists()
            is_good = isinstance(whole.get(whole.look(whole.about.get("Root")), "Pages"), dict)
        except (Unreadable, ValueError, IndexError, RecursionError):
            is_good = False
        if not is_good:
            whole._search()
        if whole.about.get("Encrypt") is not None:
            raise Locked
        return whole

    # A file ends with where its list begins, and each list says where the one before is.

    def _follow_lists(self) -> None:
        ends = _LIST.findall(self.data[-4096:]) or _LIST.findall(self.data)
        if not ends:
            raise Unreadable
        waiting, been = [int(ends[-1])], set()
        while waiting:
            at = waiting.pop(0)
            if at in been or not 0 <= at < len(self.data):
                continue
            been.add(at)
            reader = Reader(self.data, at)
            about = self._old_list(reader) if is_word(reader.value(), b"xref") else self._new_list(at)
            for key, value in about.items():
                self.about.setdefault(key, value)
            waiting += [about[key] for key in ("XRefStm", "Prev") if type(about.get(key)) is int]

    def _old_list(self, reader: Reader) -> dict[str, Any]:
        while True:
            first = reader.value()
            if is_word(first, b"trailer"):
                about = reader.value()
                return about if isinstance(about, dict) else {}
            count = reader.value()
            if type(first) is not int or type(count) is not int or count > _MOST_OBJECTS:
                raise Unreadable
            for number in range(first, first + count):
                place, _generation, kind = reader.value(), reader.value(), reader.value()
                if is_word(kind, b"n") and type(place) is int:
                    self._places.setdefault(number, (-1, place))
                elif not is_word(kind, b"f"):
                    raise Unreadable

    def _new_list(self, at: int) -> dict[str, Any]:
        stream = self._object_at(at)
        if not isinstance(stream, Stream):
            raise Unreadable
        widths = stream.about.get("W")
        index = stream.about.get("Index") or [0, stream.about.get("Size")]
        if not isinstance(widths, list) or len(widths) < 3 or not all(type(one) is int and 0 <= one <= 8 for one in widths):
            raise Unreadable
        if not sum(widths[:3]) or not isinstance(index, list) or not all(type(one) is int for one in index):
            raise Unreadable
        data, step, here = stream.data(), sum(widths[:3]), 0
        middle, last = widths[0], widths[0] + widths[1]
        for first, count in zip(index[::2], index[1::2], strict=False):
            for number in range(first, first + min(count, _MOST_OBJECTS)):
                row = data[here : here + step]
                if len(row) < step:
                    break
                here += step
                kind = int.from_bytes(row[:middle], "big") if middle else 1
                place = int.from_bytes(row[middle:last], "big")
                if kind == 1:
                    self._places.setdefault(number, (-1, place))
                elif kind == 2:
                    self._places.setdefault(number, (place, int.from_bytes(row[last:], "big")))
        return stream.about

    def _search(self) -> None:
        """For a file whose lists are broken: goes through all of it. What comes last counts."""
        for one in (self.about, self._places, self._known, self._packs):
            one.clear()
        for found in _OBJECT.finditer(self.data):
            self._places[int(found[1])] = (-1, found.start())
        for found in re.finditer(rb"\btrailer\b", self.data):
            about = Reader(self.data, found.end()).value()
            if isinstance(about, dict):
                self.about.update(about)
        packs = []
        for number in list(self._places):
            one = self.look(Ref(number))
            about = one.about if isinstance(one, Stream) else one
            kind = about.get("Type") if isinstance(about, dict) else None
            if kind == "ObjStm":
                packs.append(number)
            elif kind == "XRef":
                self.about.update({key: value for key, value in about.items() if key in ("Root", "Info", "Encrypt")})
            elif kind == "Catalog":
                self.about.setdefault("Root", Ref(number))
        for pack in packs:
            for number, one in self._pack(pack).items():
                self._places.setdefault(number, (pack, 0))
                if isinstance(one, dict) and one.get("Type") == "Catalog":
                    self.about.setdefault("Root", Ref(number))
        self._known.clear()

    def _object_at(self, at: int) -> Any:
        reader = Reader(self.data, at)
        number, _generation, word = reader.value(), reader.value(), reader.value()
        if type(number) is not int or not is_word(word, b"obj"):
            raise Unreadable
        value = reader.value()
        if not isinstance(value, dict):
            return None if value is END or type(value) is Word else value
        begins = _STREAM.match(self.data, reader.at)
        if begins is None:
            return value
        start, size = begins.end(), self.look(value.get("Length"))
        if type(size) is not int or size < 0 or not _ENDS.match(self.data, start + size):
            end = self.data.find(b"endstream", start)
            size = (end if end >= 0 else len(self.data)) - start
        return Stream(value, self.data[start : start + size], self)

    def _pack(self, number: int) -> dict[int, Any]:
        """Many small objects in one stream."""
        if number in self._packs:
            return self._packs[number]
        self._packs[number] = found = {}
        stream = self.look(Ref(number))
        if not isinstance(stream, Stream):
            return found
        first, count = self.get(stream, "First"), self.get(stream, "N")
        if type(first) is not int or type(count) is not int:
            return found
        data = stream.data()
        heads = Reader(data[:first])
        for _ in range(min(count, len(data))):
            one, at = heads.value(), heads.value()
            if type(one) is int and type(at) is int:
                value = Reader(data, first + at).value()
                found[one] = None if value is END or type(value) is Word else value
        return found

    def look(self, value: Any) -> Any:
        """The value itself, where a file only says which object it is."""
        for _ in range(_DEEPEST):
            if not isinstance(value, Ref):
                return value
            value = self._object(value.number)
        return None

    def _object(self, number: int) -> Any:
        if number in self._known:
            return self._known[number]
        if number not in self._places or number in self._asked:
            return None
        self._asked.add(number)
        pack, at = self._places[number]
        try:
            value = self._pack(pack).get(number) if pack >= 0 else self._object_at(at)
        except (Unreadable, ValueError, IndexError):
            value = None
        finally:
            self._asked.discard(number)
        self._known[number] = value
        return value

    def get(self, holder: Any, key: str) -> Any:
        about = holder.about if isinstance(holder, Stream) else holder
        return self.look(about.get(key)) if isinstance(about, dict) else None

    def pages(self) -> list[dict[str, Any]]:
        """Every page, with what it has from the ones above it."""
        found: list[dict[str, Any]] = []
        top = self.look(self.about.get("Root"))
        waiting: list[tuple[Any, dict[str, Any]]] = [(top.get("Pages") if isinstance(top, dict) else None, {})]
        been: set[int] = set()
        while waiting:
            ref, given = waiting.pop()
            if isinstance(ref, Ref):
                if ref.number in been:
                    continue
                been.add(ref.number)
            page = self.look(ref)
            if not isinstance(page, dict):
                continue
            kids = self.look(page.get("Kids"))
            if isinstance(kids, list):
                if "Resources" in page:
                    given = {"Resources": page["Resources"]}
                waiting += [(kid, given) for kid in reversed(kids)]
                continue
            if self.look(page.get("Type")) not in (None, "Page"):
                continue
            found.append({**given, **page})
            if len(found) > _MOST_PAGES:
                raise TooLarge
        return found


def text_of(value: Any) -> str:
    """A text that is not on a page, such as the title."""
    if not isinstance(value, bytes):
        return ""
    if value.startswith((b"\xfe\xff", b"\xff\xfe")):
        return value.decode("utf-16", "replace")
    if value.startswith(b"\xef\xbb\xbf"):
        return value[3:].decode("utf-8", "replace")
    return value.decode("cp1252", "replace")
