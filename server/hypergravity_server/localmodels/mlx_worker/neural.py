"""The Neural Engine, by way of a small library of our own (`libneural.dylib`, from mac/engines/neural)."""

from __future__ import annotations

import ctypes as c
import sys
from collections.abc import Sequence
from functools import cache
from pathlib import Path
from typing import Any, NamedTuple

import mlx.core as mx
import numpy as np

from .programs import Program

_DONE, _FAILED = 0, 1
_ROOM = 1000


class NoNeural(Exception):
    """This chip can't do it here, or no more. The other one can."""


class _Part(c.Structure):
    _fields_ = (
        ("weights", c.c_void_p), ("scales", c.c_void_p), ("biases", c.c_void_p),
        ("wide", c.c_long), ("row", c.c_long), ("rows", c.c_long), ("column", c.c_long), ("columns", c.c_long),
        ("scale", c.c_float), ("upper", c.c_int), ("memory", c.c_void_p),
    )


@cache
def _library() -> Any:
    file = next((file for place in sys.path if (file := Path(place) / "libneural.dylib").is_file()), None)
    if file is None:
        raise NoNeural("The library for it is not there.")
    try:
        found = c.CDLL(str(file))
    except OSError as why:
        raise NoNeural(str(why)) from None
    if not hasattr(found, "neural_size_of_part") or found.neural_size_of_part() != c.sizeof(_Part):
        raise NoNeural("The library for it is from another build.")
    thing, many, why = c.c_void_p, c.c_long, (c.c_char_p, c.c_long)
    for name, back, takes in (
        ("neural_program", thing, (c.c_char_p, many, *why)), ("neural_memory", thing, (many, many)),
        ("neural_call", thing, (thing, many, c.POINTER(c.c_char_p), c.POINTER(thing), *why)), ("neural_let_go", None, (thing,)),
        ("neural_board", thing, (many, many)), ("neural_stop", None, (thing,)), ("neural_end", None, (thing,)),
        ("neural_idle", c.c_double, (thing,)),
        ("neural_fill", c.c_int, (thing, many, many, c.POINTER(_Part), many, c.c_int)),
        ("neural_chain", c.c_int, (thing, many, many, c.POINTER(thing), *[thing] * 4, many, *why)),
    ):
        call = getattr(found, name)
        call.restype, call.argtypes = back, takes
    return found


class _Held:
    """Something the library has made. It goes when nobody has it any more."""

    at: int | None = None

    def __init__(self, made: int | None, why: c.Array[c.c_char] | None = None) -> None:
        self.at = made
        if not made:
            raise NoNeural(why.value.decode("utf-8", "replace") if why else "There is no memory for it.")

    def __del__(self) -> None:
        if self.at:
            _library().neural_let_go(self.at)


class Memory(_Held):
    """Rows of numbers of 16 bits, all zero, which the processor and the Neural Engine share."""

    def __init__(self, rows: int, columns: int) -> None:
        super().__init__(_library().neural_memory(rows, columns))


class Ready(_Held):
    """A program that is ready to run."""

    def __init__(self, program: Program) -> None:
        why, contents = c.create_string_buffer(_ROOM), program.written()
        super().__init__(_library().neural_program(contents, len(contents), why, _ROOM), why)
        self._names = [*program.given, *program.found]

    def call(self, **memories: Memory) -> _Held:
        """A run with these, again and again."""
        why, many = c.create_string_buffer(_ROOM), len(self._names)
        names = (c.c_char_p * many)(*(name.encode() for name in self._names))
        given = (c.c_void_p * many)(*(memories[name].at for name in self._names))
        return _Held(_library().neural_call(self.at, many, names, given, why, _ROOM), why)


class Packed:
    """The weights of one matrix in 4 bits, for the processor."""

    def __init__(self, layer: Any) -> None:
        # MLX and the processor use the same memory. These keep it there.
        self._parts = [np.array(layer.weight, copy=False)]
        self._parts += [np.array(mx.view(a, mx.uint16), copy=False) for a in (layer.scales, layer.biases)]
        self._wide, self._upper = layer.weight.shape[1] * 8, layer.scales.dtype == mx.bfloat16

    def part(self, row: int, rows: int, column: int, columns: int, scale: float, memory: Memory) -> _Part:
        """Some rows and columns, turned and times `scale`."""
        return _Part(*(a.ctypes.data for a in self._parts), self._wide, row, rows, column, columns, scale, self._upper, memory.at)


class Way(NamedTuple):
    """Where rows of numbers go in: a run for each step, and the first and the last memory."""

    calls: Sequence[_Held]
    into: Memory
    out: Memory


class Board:
    """Lets the threads of one piece of work wait for each other. See neural.m."""

    def __init__(self, steps: int, users: int) -> None:
        self._at = _library().neural_board(steps, users)

    def stop(self) -> None:
        _library().neural_stop(self._at)

    def end(self) -> None:
        """Only when all threads are back."""
        _library().neural_end(self._at)

    def idle(self) -> float:
        """For how many seconds the Neural Engine had nothing to do up to now, since it began."""
        return _library().neural_idle(self._at)

    def fill(self, step: int, before: int, parts: list[_Part], threads: int) -> bool:
        """Unpacks weights once nobody needs those of the step `before`. False if it is all over."""
        return _library().neural_fill(self._at, step, before, (_Part * len(parts))(*parts), len(parts), threads) == _DONE

    def chain(self, first: int, way: Way, given: np.ndarray, found: np.ndarray) -> None:
        why, many = c.create_string_buffer(_ROOM), len(way.calls)
        calls = (c.c_void_p * many)(*(call.at for call in way.calls))
        ended = _library().neural_chain(
            self._at, first, many, calls, way.into.at, way.out.at, given.ctypes.data, found.ctypes.data, len(given), why, _ROOM,
        )
        if ended == _FAILED:
            raise NoNeural(why.value.decode("utf-8", "replace"))
