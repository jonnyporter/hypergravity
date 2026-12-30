"""How much memory a model needs, how much this Mac has, and how long a conversation can be.

Nothing of a model may go to the disk, so everything is counted before it is loaded: the weights,
the conversation at its full length, and room to work.
"""

from __future__ import annotations

import ctypes
import subprocess
import sys
from dataclasses import dataclass, replace
from typing import Literal

from ..config import GIB, get_memory_telemetry, get_total_memory_bytes
from ..hardware import get_hardware_telemetry
from .find import Found
from .mac import windows_gpu_memory, windows_is_plugged_in, windows_memory_status

MIB = 1024 * 1024
# A missing model limit is not permission to reserve a million tokens.
UNKNOWN_LIMIT = 131072
STEPS = (1048576, 786432, 524288, 393216, 262144, 196608, 131072, 98304, 65536, 49152, 32768, 24576, 16384, 8192)
# An agent needs this much to work. Below it a model is only good for short questions.
USEFUL = 32768
LEAST = 8192
# Upper bound for a model that names no limit of its own.
MOST = 1_048_576
# Above this, room for a second conversation comes first.
PLENTY = 65536
# Room the engines need beside the weights and the conversation: 1.1 GB for MLX and 0.7 GB for
# llama.cpp were the most in tests with long texts, and some is kept in hand.
_WORK = {"mlx": 1400 * MIB, "gguf": 1000 * MIB}
# What is read at once. A sliding window is this much longer while a text is read.
_AT_ONCE = {"mlx": 2048, "gguf": 512}
# Some families look up the distance of two words. llama.cpp keeps this many bytes for each pair of a
# word that it reads and a word of the conversation.
_PER_PAIR = 12
# Kept for macOS and the files it holds ready.
_RESERVE = int(1.5 * GIB)
# Other apps give back about this share of what they use when a model needs it: what nobody looks at is
# compressed or goes to the disk. On a Mac with 36 GB, 18 of them in use, a model of 22 GB got its room.
# One of 28 GB did not, and read its files from the drive for ten minutes without an answer.
_GIVEN_BACK = 0.5
# Conversations longer than this pack older tokens in 8 bits with one 16-bit factor per row.
# The numbers match `mlx_worker/machine.py` and `mlx_worker/long.py`, which the helper cannot import.
PACK_AFTER = 131072
PACK_OPEN = 32768 + 8192 + 2048 + 256
PACK_BYTES = 130
UNPACKED_BYTES = 256


@dataclass(frozen=True)
class Room:
    """What this Mac can give a model: ever, without pushing other apps aside, and what those can
    give back besides."""

    limit: int
    free: int
    from_others: int = 0


def can_pack(found: Found) -> bool:
    """Whether this model packs older tokens of a very long conversation in 8 bits."""
    return found.form == "mlx" and found.family == "muse_glimmer"


def conversation_bytes(found: Found, tokens: int) -> int:
    """Memory for a conversation of this length."""
    shape = found.shape
    per_token, windows = int(shape.get("per_token") or 0), shape.get("windows") or {}
    if not per_token and not windows and not shape.get("fixed"):
        # Nothing is known about it. A generous guess by size.
        return tokens * found.size // 60_000
    if can_pack(found) and tokens > PACK_AFTER:
        # Stays flat until packing pays off, so a longer conversation never counts as smaller.
        packed = PACK_OPEN * per_token + (tokens - PACK_OPEN) * per_token * PACK_BYTES // UNPACKED_BYTES
        full = max(PACK_AFTER * per_token, packed)
    else:
        full = per_token * tokens
    total = full + int(shape.get("fixed") or 0)
    for window, each in windows.items():
        total += each * min(tokens, int(window) + _AT_ONCE.get(found.form, 512))
    return total


# Copies of what can't be taken back in a conversation: the windows and the summaries. They make it
# possible to go back to the end of the last question, instead of reading everything again.
_COPIES_BYTES = 1024 * MIB


def copy_bytes(found: Found) -> int:
    windows = found.shape.get("windows") or {}
    return int(found.shape.get("fixed") or 0) + sum(
        each * (int(window) + _AT_ONCE.get(found.form, 512)) for window, each in windows.items()
    )


def copies(found: Found, conversations: int = 1) -> int:
    """How many each conversation has."""
    each = copy_bytes(found)
    if not each:
        return 2
    return max(2 if conversations == 1 else 3, min(16, _COPIES_BYTES // each // conversations))


def file_bytes(found: Found, tokens: int) -> int:
    """About how large what was read for a conversation is on the disk."""
    return conversation_bytes(found, tokens) + copies(found) * copy_bytes(found)


def conversations(found: Found, spare: int) -> int:
    """How many the engine can hold at once. They share the memory for the length, but what can't
    be taken back exists once for each, with its copies."""
    each = copy_bytes(found)
    return 1 + min(3, max(0, spare) // _another(found)) if each else 4


def _another(found: Found) -> int:
    return copy_bytes(found) * (1 + copies(found, 2))


def needed(found: Found, tokens: int) -> int:
    pairs = tokens * _AT_ONCE["gguf"] if found.shape.get("pairs") else 0
    return (
        found.size + found.eyes_size + conversation_bytes(found, tokens)
        + copies(found) * copy_bytes(found) + _WORK.get(found.form, 0) + pairs * _PER_PAIR
    )


def fits(found: Found, tokens: int, room: Room) -> Literal["yes", "tight", "no"]:
    """`yes`, `tight` when other apps have to give memory back, or `no`."""
    need = needed(found, tokens)
    if need > room.limit:
        return "no"
    return "yes" if need <= room.free else "tight"


def can_make_room(found: Found, tokens: int, room: Room) -> bool:
    """What is free now plus the estimated share other apps can release."""
    return needed(found, tokens) <= min(room.limit, room.free + room.from_others)


def automatic_steps(limit: int) -> list[int]:
    top = min(limit or UNKNOWN_LIMIT, MOST)
    return [top, *(s for s in STEPS if s < top)]


def longest(found: Found, room: Room, *, preferred: int = 0) -> int:
    """Automatic length. Check current pressure separately before loading."""
    steps = automatic_steps(found.context)
    if preferred:
        fixed = min(preferred, steps[0])
        if fits(found, fixed, room) != "no":
            return fixed
    for step in steps:
        # Two sessions at work need more than one very long conversation.
        both = Room(room.limit, room.free - _another(found)) if step > PLENTY else room
        if step >= USEFUL and fits(found, step, both) == "yes":
            return step
    tight = [step for step in steps if step <= USEFUL and fits(found, step, room) != "no"]
    # An agent needs room for tool results too. Temporary pressure should
    # prompt the person before the first message, not strand the second one.
    if found.uses_tools and USEFUL in tight:
        return USEFUL
    given = (step for step in tight if can_make_room(found, step, room))
    return next(given, tight[-1] if tight else 0)


def most_possible(found: Found, room: Room) -> int:
    """The longest conversation that fits into this Mac at all, up to the model's limit or in
    steps of 1024 tokens."""
    limit = found.context or MOST
    if fits(found, limit, room) != "no":
        return limit
    low, high = 0, limit // 1024
    while low < high:
        middle = (low + high + 1) // 2
        if fits(found, middle * 1024, room) == "no":
            high = middle - 1
        else:
            low = middle
    return low * 1024


# --- With a helper model ----------------------------------------------------------------------

# Room that a helper needs to work, beside its weights and its own view of the conversation.
_HELPER_WORK = 300 * MIB


def together(found: Found, helper: Found | None) -> Found:
    """A model with the one that guesses for it, as if they were one. `None` is for a model that
    brings along what guesses."""
    if helper is None:
        return replace(found, size=found.size + _HELPER_WORK)
    mine, its = found.shape, helper.shape
    windows = {int(window): each for window, each in (mine.get("windows") or {}).items()}
    for window, each in (its.get("windows") or {}).items():
        windows[int(window)] = windows.get(int(window), 0) + each
    shape = mine | {"windows": windows} | {
        name: int(mine.get(name) or 0) + int(its.get(name) or 0) for name in ("per_token", "fixed")
    }
    return replace(found, size=found.size + helper.size + _HELPER_WORK, shape=shape)


def length_with_helper(found: Found, helper: Found | None, wished: int, room: Room) -> int:
    """How long a conversation can be when the helper comes along, or 0 when it has to stay out.

    Words that come twice as fast are worth more than room for a very long conversation, but not
    less than one that is long enough to work."""
    both = together(found, helper)
    most = found.context or MOST
    length = min(wished, most) if wished else longest(both, room)
    enough = length if wished else min(USEFUL, most)
    return length if length >= enough and fits(both, length, room) == "yes" else 0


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


def clear_limit_cache() -> None:
    """Clear the cached graphics working-set limit."""
    global _limit
    _limit = None


def graphics_limit() -> int:
    """How much memory the system lets the graphics chip keep (Metal working set, discrete GPU VRAM, or RAM share)."""
    global _limit
    if _limit is None:
        if sys.platform == "win32":
            vram_total, _ = windows_gpu_memory()
            if vram_total >= 2 * GIB:
                _limit = vram_total
            else:
                ram_total, _, _ = windows_memory_status()
                total = ram_total or get_total_memory_bytes()
                _limit = int(total * (0.66 if total < 36 * GIB else 0.75))
            return _limit
        total = get_total_memory_bytes()
        if sys.platform == "darwin":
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
                _limit = int(total * (0.66 if total < 36 * GIB else 0.75))
        else:
            hw = get_hardware_telemetry()
            vram_gb = hw.get("gpu_memory_total_gb")
            if not hw.get("memory_unified") and isinstance(vram_gb, (int, float)) and vram_gb >= 2.0:
                _limit = int(vram_gb * GIB * 0.90)
            else:
                fallback = int(total * 0.75)
                # If a discrete GPU is present without VRAM telemetry yet (e.g. cold wake timeout),
                # return the fallback without caching it permanently.
                has_unmeasured_gpu = any(
                    not g.get("unified") and g.get("memory_total_gb") is None
                    for g in (hw.get("gpus") or ())
                )
                if has_unmeasured_gpu:
                    return fallback
                _limit = fallback
    return _limit


def is_plugged_in() -> bool:
    """Whether this computer runs on mains power. A desktop without a battery always does."""
    if sys.platform == "darwin":
        try:
            power = ctypes.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
            power.IOPSGetTimeRemainingEstimate.restype = ctypes.c_double
            return bool(power.IOPSGetTimeRemainingEstimate() == -2.0)
        except (OSError, AttributeError):
            return False
    if sys.platform == "win32":
        return windows_is_plugged_in()
    if sys.platform.startswith("linux"):
        from pathlib import Path

        supply = Path("/sys/class/power_supply")
        if not supply.is_dir():
            return True
        try:
            entries = list(supply.iterdir())
        except OSError:
            return True
        has_battery = False
        for entry in entries:
            try:
                kind = (entry / "type").read_text(encoding="utf-8", errors="replace").strip().lower()
                if kind == "battery":
                    has_battery = True
                elif kind == "mains":
                    if (entry / "online").read_text(encoding="utf-8", errors="replace").strip() == "1":
                        return True
            except OSError:
                continue
        return not has_battery
    return True


def is_memory_critical() -> bool:
    """Whether the OS is about to end programs because there is no memory left."""
    if sys.platform == "darwin":
        level, size = ctypes.c_int(0), ctypes.c_size_t(4)
        asked = ctypes.CDLL(None).sysctlbyname(
            b"kern.memorystatus_vm_pressure_level", ctypes.byref(level), ctypes.byref(size), None, 0
        )
        return asked == 0 and level.value >= 4
    if sys.platform == "win32":
        total, avail, load_pct = windows_memory_status()
        return total > 0 and (load_pct >= 95 or avail < GIB)
    seen = get_memory_telemetry()
    total = seen.get("memory_total_gb") or 0.0
    avail = seen.get("memory_available_gb") or 0.0
    return total > 0 and avail < min(1.0, total * 0.05)


def room_usual() -> Room:
    """What a model has on this computer when only a few apps are open. For choosing one to fetch."""
    limit = graphics_limit()
    return Room(limit=limit, free=limit * 9 // 10)


def room_now(given_back: int = 0) -> Room:
    """`given_back` is what a loaded model of ours takes, which goes before the next one comes."""
    limit = graphics_limit()
    if sys.platform == "win32":
        vram_total, vram_budget = windows_gpu_memory()
        if vram_total >= 2 * GIB:
            free_vram = vram_budget if vram_budget is not None else max(0, limit - GIB)
            free = max(0, min(limit, free_vram + given_back))
            others = max(0, limit - free)
            return Room(limit, free, max(0, int(others * _GIVEN_BACK)))
        ram_total, ram_avail, _ = windows_memory_status()
        if ram_total > 0:
            free = max(0, min(limit, ram_avail - _RESERVE + given_back))
            others = max(0, ram_total - ram_avail - given_back)
            return Room(limit, free, max(0, int(others * _GIVEN_BACK)))
    seen = get_memory_telemetry()
    if sys.platform != "darwin":
        hw = get_hardware_telemetry(mem=seen)
        vram_avail = hw.get("gpu_memory_available_gb")
        if not hw.get("memory_unified") and isinstance(vram_avail, (int, float)) and vram_avail >= 0:
            vram_reserve = 256 * MIB
            free = int(vram_avail * GIB) - vram_reserve + given_back
            return Room(limit, max(0, min(limit, free)), 0)
    free = int(seen["memory_available_gb"] * GIB) - _RESERVE + given_back
    others = int(seen["memory_used_gb"] * GIB) - given_back
    return Room(limit, max(0, min(limit, free)), max(0, int(others * _GIVEN_BACK)))
