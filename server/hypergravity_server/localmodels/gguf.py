"""Reads what a GGUF file says about itself. Only its beginning, never the weights."""

from __future__ import annotations

import io
import os
import struct
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, BinaryIO

from . import drives

_MAGIC = b"GGUF"
_NUMBERS = {
    0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?",
    10: "<Q", 11: "<q", 12: "<d",
}
_STRING, _LIST = 8, 9
# A header with more than this is broken or made to cause trouble.
_MOST_KEYS = 4096
_MOST_ITEMS = 4_000_000
_MOST_TEXT = 4 * 1024 * 1024
_MOST_BYTES = 256 * 1024 * 1024
_AT_ONCE = 2 * 1024 * 1024
_LENGTH = struct.Struct("<Q")


class NotGguf(ValueError):
    """No GGUF file, or one whose beginning can't be read."""


class _Reader:
    """Goes through the beginning of a file and reads only as far as it is needed.

    Not with a mapped file: a drive that is unplugged meanwhile would end the whole helper.
    """

    def __init__(
        self, file: BinaryIO, size: int, next_step: Callable[[], None] = lambda: None
    ) -> None:
        """`next_step` is called before each part that is read."""
        self.file = file
        self.size = size
        self.next_step = next_step
        self.data = bytearray()
        self.at = 0

    def have(self, end: int) -> None:
        if end <= len(self.data):
            return
        if end > self.size or end > _MOST_BYTES:
            raise NotGguf("the file ends too early")
        while len(self.data) < end:
            self.next_step()
            more = self.file.read(max(_AT_ONCE, end - len(self.data)))
            if not more:
                raise NotGguf("the file ends too early")
            self.data += more

    def number(self, form: str) -> Any:
        size = struct.calcsize(form)
        self.have(self.at + size)
        value = struct.unpack_from(form, self.data, self.at)[0]
        self.at += size
        return value

    def skip(self, size: int) -> None:
        self.have(self.at + size)
        self.at += size

    def text(self) -> str:
        size = self.number("<Q")
        if size > _MOST_TEXT:
            raise NotGguf("a text is too long")
        start = self.at
        self.skip(size)
        return bytes(self.data[start : self.at]).decode("utf-8", "replace")

    def value(self, kind: int) -> Any:
        if kind in _NUMBERS:
            return self.number(_NUMBERS[kind])
        if kind == _STRING:
            return self.text()
        if kind != _LIST:
            raise NotGguf(f"unknown kind of value {kind}")
        inner, count = self.number("<I"), self.number("<Q")
        if count > _MOST_ITEMS:
            raise NotGguf("a list is too long")
        if inner in _NUMBERS:
            size = struct.calcsize(_NUMBERS[inner])
            start = self.at
            self.skip(size * count)
            # Short lists hold figures per layer. Long ones belong to the tokenizer.
            if count > 512:
                return None
            form = f"<{count}{_NUMBERS[inner][1]}"
            return list(struct.unpack_from(form, self.data, start))
        if inner != _STRING:
            raise NotGguf("a list of lists")
        # The words of the tokenizer, up to a million of them. They are only passed over.
        at, length = self.at, _LENGTH.unpack_from
        for _ in range(count):
            if at + 8 > len(self.data):
                self.have(at + 8)
            at += 8 + length(self.data, at)[0]
        self.have(at)
        self.at = at
        return None


def _keys(reader: _Reader) -> Iterator[tuple[str, Any]]:
    reader.skip(4)
    if reader.data[:4] != _MAGIC:
        raise NotGguf("not a GGUF file")
    if reader.number("<I") not in (2, 3):
        raise NotGguf("a version that is not known")
    reader.skip(8)
    keys = reader.number("<Q")
    if keys > _MOST_KEYS:
        raise NotGguf("too many keys")
    for _ in range(keys):
        name = reader.text()
        value = reader.value(reader.number("<I"))
        if value is not None:
            yield name, value


def read_header(path: Path) -> dict[str, Any]:
    """All keys with their values. Long lists are left out."""
    try:
        with open(path, "rb", buffering=0) as file:
            size = os.fstat(file.fileno()).st_size
            return dict(_keys(_Reader(file, size, lambda: drives.at(path))))
    except (ValueError, struct.error) as exc:
        raise exc if isinstance(exc, NotGguf) else NotGguf(str(exc)) from exc


def read_beginning(data: bytes) -> dict[str, Any]:
    """The same from the first bytes of a file: as many keys as are whole in them. The figures
    about the model come first, the words of the tokenizer later."""
    found: dict[str, Any] = {}
    try:
        for name, value in _keys(_Reader(io.BytesIO(data), len(data))):
            found[name] = value
    except (ValueError, struct.error) as exc:
        if not found:
            raise exc if isinstance(exc, NotGguf) else NotGguf(str(exc)) from exc
    return found
