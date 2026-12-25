"""How much memory a model needs, how much this Mac has, and how long a conversation can be.

Nothing of a model may go to the disk, so everything is counted before it is loaded: the weights,
the conversation at its full length, and room to work.
"""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass

from ..config import GIB, get_memory_telemetry, get_total_memory_bytes
from .find import Found

MIB = 1024 * 1024
# Lengths a model gets by itself. Longer ones cost memory that is seldom used.
STEPS = (131072, 98304, 65536, 49152, 32768, 24576, 16384, 8192)
# An agent needs this much to work. Below it a model is only good for short questions.
USEFUL = 32768
LEAST = 8192
# Room the engines need beside the weights and the conversation: 1.1 GB for MLX and 0.7 GB for
# llama.cpp were the most in tests with long texts, and some is kept in hand.
_WORK = {"mlx": 1400 * MIB, "gguf": 1000 * MIB}
# What is read at once. A sliding window is this much longer while a text is read.
_AT_ONCE = {"mlx": 2048, "gguf": 512}
# Kept for macOS and the files it holds ready.
_RESERVE = int(1.5 * GIB)


@dataclass(frozen=True)
class Room:
    """What this Mac can give a model: ever, and without pushing other apps aside."""

    limit: int
    free: int


def conversation_bytes(found: Found, tokens: int) -> int:
    """Memory for a conversation of this length."""
    shape = found.shape
    per_token, windows = int(shape.get("per_token") or 0), shape.get("windows") or {}
    if not per_token and not windows and not shape.get("fixed"):
        # Nothing is known about it. A generous guess by size.
        return tokens * found.size // 60_000
    total = per_token * tokens + int(shape.get("fixed") or 0)
    for window, each in windows.items():
        total += each * min(tokens, int(window) + _AT_ONCE.get(found.form, 512))
    return total


# Copies of what can't be taken back in a conversation: the windows and the summaries. They make it
# possible to go back to the end of the last question, instead of reading everything again.
_COPIES_BYTES = 1024 * MIB


def _copy_bytes(found: Found) -> int:
    windows = found.shape.get("windows") or {}
    return int(found.shape.get("fixed") or 0) + sum(
        each * (int(window) + _AT_ONCE.get(found.form, 512)) for window, each in windows.items()
    )


def copies(found: Found) -> int:
    each = _copy_bytes(found)
    return max(2, min(16, _COPIES_BYTES // each)) if each else 2


def needed(found: Found, tokens: int) -> int:
    try:
        eyes = os.path.getsize(found.eyes) if found.eyes else 0
    except OSError:
        eyes = 0
    return (
        found.size + eyes + conversation_bytes(found, tokens)
        + copies(found) * _copy_bytes(found) + _WORK.get(found.form, 0)
    )


def fits(found: Found, tokens: int, room: Room) -> str:
    """`yes`, `tight` when other apps have to give memory back, or `no`."""
    need = needed(found, tokens)
    if need > room.limit:
        return "no"
    return "yes" if need <= room.free else "tight"


def longest(found: Found, room: Room) -> int:
    """What a model gets by itself: as much as is free now, and never less than is useful."""
    most = found.context or STEPS[0]
    steps = [s for s in STEPS if s <= most] or [most]
    for step in steps:
        if step >= USEFUL and fits(found, step, room) == "yes":
            return step
    for step in steps:
        if step <= USEFUL and fits(found, step, room) != "no":
            return step
    return 0


def most_possible(found: Found, room: Room) -> int:
    """The longest conversation that fits into this Mac at all, in steps of 1024 tokens."""
    low, high = 0, (found.context or STEPS[0]) // 1024
    while low < high:
        middle = (low + high + 1) // 2
        if fits(found, middle * 1024, room) == "no":
            high = middle - 1
        else:
            low = middle
    return low * 1024


# --- What this Mac has -----------------------------------------------------------------------

_ASK_METAL = """
import ctypes as c
c.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
m = c.CDLL("/System/Library/Frameworks/Metal.framework/Metal")
o = c.CDLL("/usr/lib/libobjc.A.dylib")
m.MTLCreateSystemDefaultDevice.restype = c.c_void_p
o.sel_registerName.restype = c.c_void_p
o.sel_registerName.argtypes = [c.c_char_p]
send = c.CFUNCTYPE(c.c_uint64, c.c_void_p, c.c_void_p)(("objc_msgSend", o))
print(send(m.MTLCreateSystemDefaultDevice(), o.sel_registerName(b"recommendedMaxWorkingSetSize")))
"""

_limit: int | None = None


def graphics_limit() -> int:
    """How much memory macOS lets the graphics chip keep. Asked once, in a process of its own."""
    global _limit
    if _limit is None:
        total = get_total_memory_bytes()
        try:
            out = subprocess.run(
                [sys.executable, "-I", "-B", "-c", _ASK_METAL],
                capture_output=True, text=True, timeout=10, check=True,
            ).stdout
            _limit = int(out.strip())
        except (OSError, ValueError, subprocess.SubprocessError):
            _limit = 0
        if not total // 4 <= _limit <= total:
            # macOS gives two thirds on small Macs and three quarters on large ones.
            _limit = int(total * (0.66 if total <= 36 * GIB else 0.75))
    return _limit


def room_now(given_back: int = 0) -> Room:
    """`given_back` is what a loaded model of ours takes, which goes before the next one comes."""
    limit = graphics_limit()
    seen = get_memory_telemetry()
    free = int(seen["memory_available_gb"] * GIB) - _RESERVE + given_back
    return Room(limit=limit, free=max(0, min(limit, free)))
