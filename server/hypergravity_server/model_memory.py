"""How much memory the loaded model really takes, and how much of it must lie on the disk.

LM Studio says how large a model's file is, not where the model is now. macOS compresses what
nobody has used for a while. That stays in memory, and only what does not fit there goes to the
disk. No figure says for one program which of the two it was. So only the part that can't be in
memory counts as moved to the disk: a model that is merely compressed is in memory.
"""

from __future__ import annotations

import asyncio
import os
import re
import sys
import time
from pathlib import Path

from . import platform
from .config import GIB, _run_short_cmd, is_local_lm_studio_url, parse_vm_stat

# LM Studio runs each model in a program of its own from this folder.
_ENGINE_FOLDER = "/.lmstudio/"
_AMOUNT_RE = re.compile(r"^(\d+(?:\.\d+)?)([BKMGT])[+-]?$")
_UNITS = {"B": 1, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}
# Asking costs about half a second of one core, so the answer is kept this long.
_KEEP_SECONDS = 15.0
# Below this it is one of LM Studio's own small programs, not a model.
_LEAST_MODEL_BYTES = 256 * 1024**2


def parse_amount(text: str) -> int | None:
    """`19G`, `512M` or `0B`, as `top` writes it, in bytes."""
    match = _AMOUNT_RE.match(text.strip())
    if not match:
        return None
    return int(float(match.group(1)) * _UNITS[match.group(2)])


def parse_engine_pids(ps_output: str) -> list[int]:
    """The processes that LM Studio runs its models in, from `ps -axo pid=,command=`."""
    pids: list[int] = []
    for line in ps_output.splitlines():
        pid, _, command = line.strip().partition(" ")
        if not pid.isdigit():
            continue
        # Only the program itself counts, not one that has the folder in its arguments.
        program = command.strip().split(" ", 1)[0]
        if _ENGINE_FOLDER in program and os.path.basename(program) != "lms":
            pids.append(int(pid))
    return pids


def parse_top(top_output: str, pids: list[int]) -> tuple[int, int] | None:
    """Bytes in all and bytes compressed, from `top -stats pid,mem,cmprs`.

    The second figure holds what is compressed in memory and what went to the disk from there.
    """
    wanted = {str(pid) for pid in pids}
    total = 0
    squeezed = 0
    found = False
    for line in top_output.splitlines():
        parts = line.split()
        if len(parts) != 3 or parts[0].rstrip("*+-") not in wanted:
            continue
        mem, compressed = parse_amount(parts[1]), parse_amount(parts[2])
        if mem is None or compressed is None or mem < _LEAST_MODEL_BYTES:
            continue
        total += mem
        squeezed += min(mem, compressed)
        found = True
    return (total, squeezed) if found else None


def certainly_on_disk(squeezed: int, vm_stat_output: str) -> int:
    """The part of `squeezed` that all compressed memory of the Mac has no room for."""
    page_size, counts = parse_vm_stat(vm_stat_output)
    in_memory = counts.get("pages stored in compressor")
    if in_memory is None:
        return 0
    return max(0, squeezed - in_memory * page_size)


def _measure_on_windows() -> tuple[int, int] | None:
    """What the engines of LM Studio hold in memory. Windows does not say of a program how much of it is on the disk."""
    import ctypes

    from .platform.win_callers import query_pid_image_path

    class About(ctypes.Structure):
        _fields_ = [("size", ctypes.c_ulong), ("faults", ctypes.c_ulong), *((f"n{i}", ctypes.c_size_t) for i in range(8))]

    kernel = ctypes.WinDLL("kernel32")  # type: ignore[attr-defined]
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.K32GetProcessMemoryInfo.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong)
    kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
    total = 0
    for pid in platform.snapshot_processes():
        program = (query_pid_image_path(pid) or "").replace("\\", "/").lower()
        if _ENGINE_FOLDER not in program or program.endswith("/lms.exe"):
            continue
        may_look = 0x1000
        if handle := kernel.OpenProcess(may_look, False, pid):
            about = About(size=ctypes.sizeof(About))
            if kernel.K32GetProcessMemoryInfo(handle, ctypes.byref(about), about.size) and about.n1 >= _LEAST_MODEL_BYTES:
                total += about.n1  # The working set.
            kernel.CloseHandle(handle)
    return (total, 0) if total else None


def _measure_on_linux(proc: Path = Path("/proc")) -> tuple[int, int] | None:
    """Linux says for each program what is in memory and what went to the disk."""
    total = moved = 0
    for folder in proc.glob("[0-9]*"):
        try:
            program = os.readlink(folder / "exe")
            if _ENGINE_FOLDER not in program or os.path.basename(program) == "lms":
                continue
            said = dict(line.split(":", 1) for line in (folder / "status").read_text(encoding="utf-8").splitlines() if ":" in line)
            here, away = (int(said.get(name, "0").split()[0]) * 1024 for name in ("VmRSS", "VmSwap"))
        except (OSError, ValueError, IndexError):
            continue
        if here + away >= _LEAST_MODEL_BYTES:
            total, moved = total + here + away, moved + away
    return (total, moved) if total else None


def measure() -> tuple[int, int] | None:
    if sys.platform == "win32":
        return _measure_on_windows()
    if sys.platform != "darwin":
        return _measure_on_linux()
    ps_output = _run_short_cmd(["/bin/ps", "-axo", "pid=,command="])
    pids = parse_engine_pids(ps_output or "")[:16]
    if not pids:
        return None
    args = ["/usr/bin/top", "-l", "1"]
    for pid in pids:
        args += ["-pid", str(pid)]
    args += ["-stats", "pid,mem,cmprs"]
    # A Mac that is short of memory answers slowly, which is when this matters most.
    top_output = _run_short_cmd(args, timeout=6.0)
    found = parse_top(top_output or "", pids)
    if found is None:
        return None
    total, squeezed = found
    if not squeezed:
        return total, 0
    return total, certainly_on_disk(squeezed, _run_short_cmd(["/usr/bin/vm_stat"]) or "")


class ModelMemory:
    """Keeps the last answer, so that asking for the status never waits for a slow one."""

    def __init__(self) -> None:
        self._last: tuple[int, int] | None = None
        self._at: float | None = None
        self._task: asyncio.Task[None] | None = None

    async def _measure(self) -> None:
        self._last = await asyncio.to_thread(measure)
        self._at = time.monotonic()

    async def read(self, lm_studio_url: str, *, wait: float = 1.2) -> dict[str, float | None]:
        nothing: dict[str, float | None] = {
            "model_memory_gb": None,
            "model_moved_out_gb": None,
        }
        if not is_local_lm_studio_url(lm_studio_url):
            return nothing
        if self._at is None or time.monotonic() - self._at > _KEEP_SECONDS:
            if self._task is None or self._task.done():
                self._task = asyncio.create_task(self._measure())
            if self._at is None:
                try:
                    await asyncio.wait_for(asyncio.shield(self._task), timeout=wait)
                except asyncio.TimeoutError:
                    pass
        if self._last is None:
            return nothing
        total, moved = self._last
        return {
            "model_memory_gb": round(total / GIB, 2),
            "model_moved_out_gb": round(moved / GIB, 2),
        }

    def forget(self) -> None:
        """A model was loaded or unloaded, so the last answer is wrong."""
        self._at = None
        self._last = None

    async def close(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
