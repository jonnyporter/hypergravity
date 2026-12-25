"""How much memory the loaded model really takes, and how much of it lies on the disk.

LM Studio says how large a model's file is, not where the model is now. macOS moves a model that
nobody has used for a while out of memory, and it still counts as loaded.
"""

from __future__ import annotations

import asyncio
import os
import re
import time

from .config import GIB, _run_short_cmd, is_local_lm_studio_url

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
    """Bytes in all and bytes moved out of memory, from `top -stats pid,mem,cmprs`."""
    wanted = {str(pid) for pid in pids}
    total = 0
    moved = 0
    found = False
    for line in top_output.splitlines():
        parts = line.split()
        if len(parts) != 3 or parts[0].rstrip("*+-") not in wanted:
            continue
        mem, compressed = parse_amount(parts[1]), parse_amount(parts[2])
        if mem is None or compressed is None or mem < _LEAST_MODEL_BYTES:
            continue
        total += mem
        moved += min(mem, compressed)
        found = True
    return (total, moved) if found else None


def measure() -> tuple[int, int] | None:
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
    return parse_top(top_output or "", pids)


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
