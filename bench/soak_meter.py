"""Observe only the helper and its descendants. The driver lives in a separate process."""

from __future__ import annotations

import ctypes as c
import json
import math
import statistics
import threading
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import NamedTuple

from soak_home import Home, until

# macOS SDK libproc.h, sys/resource.h (rusage_info_v2) and sys/proc_info.h.
lib = c.CDLL("/usr/lib/libproc.dylib", use_errno=True)
scale = (c.c_uint32 * 2)()
assert lib.mach_timebase_info(scale) == 0
MS = scale[0] / scale[1] / 1_000_000
MIB = 1024 * 1024


class Process(NamedTuple):
    name: str
    born: int
    footprint: int
    cpu: float
    reaped: float


def process(pid: int) -> Process | None:
    # Two UUID words, ten process counters, six child counters and two disk counters.
    info = (c.c_uint64 * 20)()
    if lib.proc_pid_rusage(pid, 2, info):
        return None
    name = c.create_string_buffer(128)
    lib.proc_name(pid, name, len(name))
    return Process(name.value.decode(errors="replace"), info[10], info[9],
                   (info[2] + info[3]) * MS, (info[12] + info[13]) * MS)


def resources(pid: int) -> dict[str, float]:
    item = process(pid)
    if item is None:
        raise ProcessLookupError(pid)
    # proc_taskinfo has six 64-bit fields followed by twelve 32-bit fields.
    task = (c.c_int32 * 24)()
    if lib.proc_pidinfo(pid, 4, 0, task, c.sizeof(task)) != c.sizeof(task):
        raise OSError(c.get_errno(), "proc_taskinfo")
    files = (c.c_uint32 * 8192)()  # proc_fdinfo has two 32-bit fields.
    size = lib.proc_pidinfo(pid, 1, 0, files, c.sizeof(files))
    if not 0 < size < c.sizeof(files):
        raise OSError(c.get_errno(), "proc_fdinfo")
    types = Counter(files[1:size // 4:2])
    return dict(mib=item.footprint / MIB, fds=size // 8, vnodes=types[1], sockets=types[2], pipes=types[6],
                threads=task[21],
                cpu_ms=item.cpu, reaped_ms=item.reaped)


def descendants(pid: int) -> dict[int, Process]:
    found: dict[int, Process] = {}
    ids = (c.c_int * 256)()
    count = lib.proc_listchildpids(pid, ids, c.sizeof(ids))
    for child in ids[:max(0, count)]:
        if item := process(child):
            found[child] = item
            found.update(descendants(child))
    return found


def size(file: Path) -> int:
    try:
        return file.stat().st_size
    except FileNotFoundError:
        return 0


def slope(series: list[dict[str, float]]) -> dict[str, float]:
    """Least squares units per hundred turns, including the 400-turn baseline."""
    kept = [row for row in series if row["turn"] >= 400]
    if len(kept) < 2:
        return {}
    x = [row["turn"] / 100 for row in kept]
    return {key: round(statistics.linear_regression(x, [row[key] for row in kept]).slope, 5)
            for key in kept[0] if key != "turn"}


def frequent(durations: dict[str, list[float]]) -> dict[str, list[float]]:
    top = sorted(durations.items(), key=lambda pair: -len(pair[1]))[:10]
    return {route: [len(ms), round(statistics.median(ms), 2), round(sorted(ms)[math.ceil(.95 * len(ms)) - 1], 2)]
            for route, ms in top}


class Meter:
    def __init__(self, home: Home) -> None:
        self.home = home
        self.series: list[dict[str, float]] = []
        self.all: dict[str, list[float]] = defaultdict(list)
        self.pid = home.helper.pid
        self.seen: dict[int, Process] = {}
        self.peaks: Counter[str] = Counter()
        self.ended = threading.Event()
        self.thread = threading.Thread(target=self.follow)
        self.thread.start()

    def follow(self) -> None:
        while not self.ended.wait(.025):
            for pid, item in descendants(self.pid).items():
                self.seen[pid] = item
                self.peaks[item.name] = max(self.peaks[item.name], item.footprint)

    def sample(self, turn: int, rest: float) -> None:
        def engine() -> int | None:
            children = descendants(self.pid)
            engines = [pid for pid, p in children.items() if p.name.startswith("hypergravity")]
            return min(engines, key=lambda pid: children[pid].born, default=None)

        child = until(engine, 4)
        pids = {"helper": self.pid, "engine": child}
        before = {name: resources(pid) for name, pid in pids.items()}
        start = time.monotonic()
        time.sleep(rest)
        after = {name: resources(pid) for name, pid in pids.items()}
        elapsed = time.monotonic() - start
        row = {"turn": turn}
        for name, now in after.items():
            for field, value in now.items():
                if field.endswith("_ms"):
                    value = (value - before[name][field]) / elapsed
                row[f"{name}_{field}"] = round(value, 4)
        h = self.home
        tmp = [path for path in (h.root / "tmp").rglob("*") if path.is_file()]
        folder = h.db.parent / "engine"
        logs = list((folder / "GateLogs").glob("*.log"))
        row.update(engine_db=size(folder / "deckel.sqlite"), engine_wal=size(folder / "deckel.sqlite-wal"),
                   engine_logs=len(logs), engine_log_bytes=sum(map(size, logs)))
        histories = list((h.db.parent / "origins").glob("*.sqlite"))
        row.update(histories=len(histories), history_bytes=sum(map(size, histories)))
        row.update(tmp=len(tmp), tmp_bytes=sum(map(size, tmp)), db=size(h.db),
                   wal=size(Path(str(h.db) + "-wal")), log=size(h.log))
        others = descendants(self.pid)
        others.pop(child, None)
        row["remaining"] = len(others)
        row["children"] = 1 + len(others)
        extra = []
        for pid in others:
            try:
                extra.append(resources(pid))
            except OSError:
                if process(pid):
                    raise
        for key in ("mib", "fds", "threads"):
            row["other_" + key] = sum(item[key] for item in extra)
        self.series.append(row)
        print("sample", json.dumps(row), flush=True)
        print("children", dict(Counter(p.name for p in self.seen.copy().values())),
              "peak MiB", {k: round(v / MIB, 2) for k, v in self.peaks.copy().items()},
              "still here", [p.name for p in others.values()], flush=True)
        print("calls count median p95 ms", json.dumps(frequent(h.times)), flush=True)
        for route, durations in h.times.items():
            self.all[route].extend(durations)
        h.times.clear()

    def finish(self) -> None:
        self.ended.set()
        self.thread.join()
        def cleared() -> bool:
            return not any((p := process(pid)) and p.born == item.born for pid, item in self.seen.items())
        until(cleared, 5)
        print("after shutdown", len(self.seen), "observed children gone",
              "db", size(self.home.db), "wal", size(Path(str(self.home.db) + "-wal")),
              "log", size(self.home.log), "engine wal", size(self.home.db.parent / "engine/deckel.sqlite-wal"))
        print("overall count median p95 ms", json.dumps(frequent(self.all)))
        print("slope per 100", json.dumps(slope(self.series)), flush=True)
