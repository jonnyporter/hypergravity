"""Writes small Core ML programs. Of that format only the few parts are here that are needed.

The packages that usually do this weigh more than the whole engine. A program is a tree of numbered
fields (protocol buffers), and the numbers stand in Apple's open files for it (`Model.proto` and
`MIL.proto` in coremltools).
"""

from __future__ import annotations

import struct
from typing import Any

_HALF, _BOOL, _STRING, _INT = 10, 1, 2, 23


class Name(str):
    """What an operation has made, or what it is given."""


class Program:
    """Operations in a row, on numbers of 16 bits."""

    def __init__(self) -> None:
        self.shapes: dict[str, tuple[int, ...]] = {}
        self.given: list[Name] = []
        self.found: list[Name] = []
        self._steps: list[bytes] = []

    def take(self, name: str, *shape: int) -> Name:
        self.shapes[name] = shape
        self.given.append(Name(name))
        return self.given[-1]

    def __call__(self, kind: str, *shapes: tuple[int, ...], name: str = "", **inputs: Any) -> Any:
        """One operation. It makes something of each of these shapes."""
        names = [Name(name or f"v{len(self.shapes) + n}") for n in range(len(shapes))]
        self.shapes.update(zip(names, shapes, strict=True))
        self._steps.append(
            _field(1, kind) + b"".join(_entry(2, key, _argument(value)) for key, value in inputs.items())
            + b"".join(_field(3, _named(one, shape)) for one, shape in zip(names, shapes, strict=True))
            + _entry(5, "name", _constant(f"step{len(self._steps)}"))
        )
        return names if len(names) > 1 else names[0]

    def give(self, *names: Name) -> None:
        self.found += names

    def written(self) -> bytes:
        block = b"".join(_field(2, name) for name in self.found) + b"".join(_field(3, step) for step in self._steps)
        function = (
            b"".join(_field(1, _named(name, self.shapes[name])) for name in self.given)
            + _field(2, "CoreML7") + _entry(3, "CoreML7", block)
        )

        def about(name: str) -> bytes:
            shape = b"".join(map(_number, self.shapes[name]))
            return _field(1, name) + _field(3, _field(5, _field(1, shape) + _field(2, 65552)))

        description = b"".join(_field(1, about(name)) for name in self.given)
        description += b"".join(_field(10, about(name)) for name in self.found)
        return _field(1, 8) + _field(2, description) + _field(502, _field(1, 1) + _entry(2, "main", function))


def _number(n: int) -> bytes:
    out = bytearray()
    n &= (1 << 64) - 1
    while n > 127:
        out.append(n & 127 | 128)
        n >>= 7
    return bytes([*out, n])


def _field(number: int, value: int | str | bytes) -> bytes:
    if isinstance(value, int):
        return _number(number << 3) + _number(value)
    value = value.encode() if isinstance(value, str) else value
    return _number(number << 3 | 2) + _number(len(value)) + value


def _entry(number: int, key: str, value: bytes) -> bytes:
    return _field(number, _field(1, key) + _field(2, value))


def _tensor(kind: int, shape: tuple[int, ...]) -> bytes:
    sizes = b"".join(_field(3, _field(1, _field(1, size))) for size in shape)
    return _field(1, _field(1, kind) + _field(2, len(shape)) + sizes)


def _named(name: str, shape: tuple[int, ...]) -> bytes:
    return _field(1, name) + _field(2, _tensor(_HALF, shape))


def _value(kind: int, shape: tuple[int, ...], which: int, packed: bytes) -> bytes:
    return _field(2, _tensor(kind, shape)) + _field(3, _field(1, _field(which, packed)))


def _constant(value: Any) -> bytes:
    if isinstance(value, bool):
        return _value(_BOOL, (), 3, _field(1, bytes([value])))
    if isinstance(value, int):
        return _value(_INT, (), 2, _field(1, _number(value)))
    if isinstance(value, float):
        return _value(_HALF, (), 7, _field(1, struct.pack("<e", value)))
    return _value(_STRING, (), 4, _field(1, value))


def _argument(value: Any) -> bytes:
    if isinstance(value, Name):
        return _field(1, _field(1, value))
    if isinstance(value, list):
        return b"".join(_field(1, _field(1, name)) for name in value)
    return _field(1, _field(2, _constant(value)))
