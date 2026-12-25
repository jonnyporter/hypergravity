"""Reads what a GGUF file says about itself. Only its beginning, never the weights."""

from __future__ import annotations

import mmap
import struct
from pathlib import Path
from typing import Any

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


class NotGguf(ValueError):
    """No GGUF file, or one whose beginning can't be read."""


class _Reader:
    def __init__(self, data: mmap.mmap) -> None:
        self.data = data
        self.at = 0

    def number(self, form: str) -> Any:
        size = struct.calcsize(form)
        if self.at + size > len(self.data):
            raise NotGguf("the file ends too early")
        value = struct.unpack_from(form, self.data, self.at)[0]
        self.at += size
        return value

    def skip(self, size: int) -> None:
        self.at += size
        if size < 0 or self.at > len(self.data):
            raise NotGguf("the file ends too early")

    def text(self) -> str:
        size = self.number("<Q")
        if size > _MOST_TEXT:
            raise NotGguf("a text is too long")
        start = self.at
        self.skip(size)
        return self.data[start : self.at].decode("utf-8", "replace")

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
        for _ in range(count):
            self.skip(self.number("<Q"))
        return None


def read_header(path: Path) -> dict[str, Any]:
    """All keys with their values. Long lists are left out."""
    try:
        with open(path, "rb") as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data:
            reader = _Reader(data)
            if data[:4] != _MAGIC:
                raise NotGguf("not a GGUF file")
            reader.skip(4)
            if reader.number("<I") not in (2, 3):
                raise NotGguf("a version that is not known")
            reader.skip(8)
            keys = reader.number("<Q")
            if keys > _MOST_KEYS:
                raise NotGguf("too many keys")
            found: dict[str, Any] = {}
            for _ in range(keys):
                name = reader.text()
                value = reader.value(reader.number("<I"))
                if value is not None:
                    found[name] = value
            return found
    except (OSError, ValueError, struct.error) as exc:
        raise exc if isinstance(exc, NotGguf) else NotGguf(str(exc)) from exc
