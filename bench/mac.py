"""This Mac: what it is, and what a program does to its memory."""

from __future__ import annotations

import json
import plistlib
import re
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from hypergravity_server.localmodels.process import own_memory

GB = 1e9
LMS = str(Path.home() / ".lmstudio/bin/lms")


def said(*command: str) -> str:
    return subprocess.run(command, capture_output=True, text=True, check=False).stdout.strip()


def about() -> dict[str, Any]:
    screens = json.loads(said("system_profiler", "SPDisplaysDataType", "-json") or "{}")
    gpu = next(iter(screens.get("SPDisplaysDataType", [])), {})
    return {
        "chip": said("sysctl", "-n", "machdep.cpu.brand_string"), "model": said("sysctl", "-n", "hw.model"),
        "gpu_cores": int(gpu.get("sppci_cores") or 0),
        "memory_gb": round(int(said("sysctl", "-n", "hw.memsize")) / 2**30),
        "macos": said("sw_vers", "-productVersion"),
        "power": "battery" if "Battery Power" in said("pmset", "-g", "batt") else "mains",
    }


def swap_gb() -> float:
    used = re.search(r"used = ([\d.]+)M", said("sysctl", "-n", "vm.swapusage"))
    return round(float(used.group(1)) / 1000, 2) if used else 0.0


def swapped_out_gb() -> float:
    """All that was ever written to swap since this Mac started. It only grows."""
    pages = re.search(r"Swapouts:\s+(\d+)", said("vm_stat"))
    return round(int(pages.group(1)) * 16384 / GB, 2) if pages else 0.0


def free_share() -> int:
    """How much of the memory macOS calls free, in percent."""
    found = re.search(r"free percentage: (\d+)%", said("memory_pressure"))
    return int(found.group(1)) if found else 0


def heat() -> int:
    """0 is as it should be. From 1 on macOS holds the clock of the chip down, and times say less."""
    level = said("notifyutil", "-g", "com.apple.system.thermalpressurelevel").split()
    return int(level[-1]) if level and level[-1].isdigit() else 0


def lmstudio_pids() -> list[int]:
    lines = said("ps", "-axo", "pid=,comm=").splitlines()
    return [int(line.split(None, 1)[0]) for line in lines if "LM Studio" in line or "/.lmstudio/" in line]


def lmstudio_versions() -> dict[str, str]:
    try:
        info = plistlib.loads(Path("/Applications/LM Studio.app/Contents/Info.plist").read_bytes())
    except (OSError, plistlib.InvalidFileException):
        info = {}
    chosen = [line.split()[0] for line in said(LMS, "runtime", "ls").splitlines() if "✓" in line and "MLX" in line]
    return {"version": str(info.get("CFBundleShortVersionString", "?")), "engine": chosen[0] if chosen else "?"}


class MemoryWatch:
    """The memory of some programs, looked at twice a second."""

    def __init__(self, pids: Callable[[], list[int]]) -> None:
        self._pids, self._end = pids, threading.Event()
        self.now = self.most = self._lately = 0
        self._swapped = swapped_out_gb()
        self._thread = threading.Thread(target=self._watch, daemon=True)
        self._thread.start()

    def base(self) -> int:
        return sum(own_memory(pid) for pid in self._pids())

    def _watch(self) -> None:
        while not self._end.wait(0.5):
            self.now = self.base()
            self.most, self._lately = max(self.most, self.now), max(self._lately, self.now)

    def lately(self) -> int:
        """The most since this was asked the last time."""
        most, self._lately = self._lately, 0
        return most

    def finish(self) -> dict[str, float]:
        self._end.set()
        self._thread.join()
        return {"most_gb": round(self.most / GB, 2), "swapped_out_gb": round(swapped_out_gb() - self._swapped, 2)}
