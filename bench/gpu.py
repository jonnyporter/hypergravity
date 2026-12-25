"""How fast the GPU ran meanwhile, and how much power it took, from macOS's own counters.

A Mac that gets hot lowers the clock of its GPU, and then every engine is slower. So each number
is kept together with the clock it was measured at. Works without special rights.
"""

from __future__ import annotations

import ctypes
import re
import subprocess
import time
from ctypes import c_char_p, c_int, c_int64, c_long, c_uint32, c_uint64, c_void_p
from typing import Any

_UTF8 = 0x08000100


class GPUWatch:
    """Between `begin` and `end`: the clock in MHz while it worked, its busy share, and its watts."""

    def __init__(self) -> None:
        cf = self._cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        io = self._io = ctypes.CDLL("/usr/lib/libIOReport.dylib")
        for library, name, result, arguments in (
            (cf, "CFStringCreateWithCString", c_void_p, [c_void_p, c_char_p, c_uint32]),
            (cf, "CFStringGetCString", ctypes.c_bool, [c_void_p, c_char_p, c_long, c_uint32]),
            (cf, "CFDictionaryGetValue", c_void_p, [c_void_p, c_void_p]),
            (cf, "CFArrayGetCount", c_long, [c_void_p]),
            (cf, "CFArrayGetValueAtIndex", c_void_p, [c_void_p, c_long]),
            (cf, "CFRelease", None, [c_void_p]),
            (io, "IOReportCopyChannelsInGroup", c_void_p, [c_void_p, c_void_p, c_uint64, c_uint64, c_uint64]),
            (io, "IOReportMergeChannels", None, [c_void_p, c_void_p, c_void_p]),
            (io, "IOReportCreateSubscription", c_void_p,
             [c_void_p, c_void_p, ctypes.POINTER(c_void_p), c_uint64, c_void_p]),
            (io, "IOReportCreateSamples", c_void_p, [c_void_p, c_void_p, c_void_p]),
            (io, "IOReportCreateSamplesDelta", c_void_p, [c_void_p, c_void_p, c_void_p]),
            (io, "IOReportChannelGetGroup", c_void_p, [c_void_p]),
            (io, "IOReportChannelGetSubGroup", c_void_p, [c_void_p]),
            (io, "IOReportChannelGetChannelName", c_void_p, [c_void_p]),
            (io, "IOReportStateGetCount", c_int, [c_void_p]),
            (io, "IOReportStateGetNameForIndex", c_void_p, [c_void_p, c_int]),
            (io, "IOReportStateGetResidency", c_int64, [c_void_p, c_int]),
            (io, "IOReportSimpleGetIntegerValue", c_int64, [c_void_p, c_int]),
        ):
            function = getattr(library, name)
            function.restype, function.argtypes = result, arguments
        channels = io.IOReportCopyChannelsInGroup(self._text("GPU Stats"), self._text("GPU Performance States"), 0, 0, 0)
        energy = io.IOReportCopyChannelsInGroup(self._text("Energy Model"), None, 0, 0, 0)
        io.IOReportMergeChannels(channels, energy, None)
        self._channels = c_void_p()
        self._subscription = io.IOReportCreateSubscription(None, channels, ctypes.byref(self._channels), 0, None)
        self._clocks = _clocks()
        self.begin()

    def _text(self, text: str) -> Any:
        return self._cf.CFStringCreateWithCString(None, text.encode(), _UTF8)

    def _read(self, text: Any) -> str:
        room = ctypes.create_string_buffer(200)
        return room.value.decode() if text and self._cf.CFStringGetCString(text, room, 200, _UTF8) else ""

    def begin(self) -> None:
        self._first, self._since = self._io.IOReportCreateSamples(self._subscription, self._channels, None), time.monotonic()

    def end(self) -> dict[str, float]:
        """Also begins the next stretch."""
        last, now = self._io.IOReportCreateSamples(self._subscription, self._channels, None), time.monotonic()
        change = self._io.IOReportCreateSamplesDelta(self._first, last, None)
        seconds, busy, weighted, whole, joules = now - self._since, 0, 0.0, 0, 0.0
        items = self._cf.CFDictionaryGetValue(change, self._text("IOReportChannels"))
        for index in range(self._cf.CFArrayGetCount(items)):
            item = self._cf.CFArrayGetValueAtIndex(items, index)
            name = self._read(self._io.IOReportChannelGetChannelName(item))
            if self._read(self._io.IOReportChannelGetGroup(item)) == "Energy Model":
                if name == "GPU Energy":
                    joules = self._io.IOReportSimpleGetIntegerValue(item, 0) / 1e9
            elif name == "GPUPH":
                for state in range(self._io.IOReportStateGetCount(item)):
                    spent = self._io.IOReportStateGetResidency(item, state)
                    whole += spent
                    step = re.fullmatch(r"P(\d+)", self._read(self._io.IOReportStateGetNameForIndex(item, state)))
                    if step and spent:
                        busy += spent
                        weighted += spent * self._clocks[min(int(step.group(1)), len(self._clocks) - 1)]
        for old in (change, self._first):
            self._cf.CFRelease(old)
        self._first, self._since = last, now
        return {
            "mhz": round(weighted / busy) if busy else 0, "busy": round(busy / whole, 3) if whole else 0.0,
            "watts": round(joules / seconds, 1) if seconds else 0.0,
        }


def _clocks() -> list[float]:
    """The clock of each step, from the table of the power manager. The first one is "off"."""
    said = subprocess.run(["ioreg", "-r", "-n", "pmgr", "-w", "0"], capture_output=True, text=True, check=False).stdout
    found = re.search(r'"voltage-states9" = <([0-9a-f]+)>', said)
    if not found:
        return [0.0, 1.0]
    raw = bytes.fromhex(found.group(1))
    steps = [int.from_bytes(raw[at : at + 4], "little") for at in range(0, len(raw), 8)]
    return [step / 1e6 if step > 1e8 else step / 1e3 for step in steps]
