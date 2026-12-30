"""Power, disk, thermal, memory, and idle probe shared by night shift and rules."""

from __future__ import annotations

import ctypes
import math
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from . import platform, words
from .config import GIB, _run_short_cmd, get_db_path, get_memory_telemetry, is_memory_short
from .platform import KeepAwakeGuard as _KeepAwakeGuard
from .platform import prevent_sleep

IS_LINUX = sys.platform.startswith("linux")
if IS_LINUX:
    from . import on_linux

    KeepAwakeGuard = on_linux.KeepAwakeGuard
else:
    KeepAwakeGuard = _KeepAwakeGuard  # type: ignore[misc,assignment]

NIGHT_DISK_FLOOR_GB = 5.0
RULES_DISK_FLOOR_GB = 2.0
MEMORY_CAP_ONE_GB = 6.0
MEMORY_PAUSE_LOCAL_GB = 3.0
IDLE_PARALLEL_SECONDS = 300.0
MAX_PARALLEL_IDLE = 2
MAX_PARALLEL_ACTIVE = 1

_EPS = 1e-12
_VOLUMES_ROOT = Path("/Volumes")
_LINUX_VOLUMES = (Path("/media"), Path("/run/media"))  # and there one folder for each person
_NS_PER_SECOND = 1_000_000_000.0
_POWER_SOURCE_RE = re.compile(r"now drawing from\s+['’]([^'’]+)['’]", re.IGNORECASE)
_PERCENT_RE = re.compile(r"\b(\d{1,3})%")
_HID_IDLE_RE = re.compile(r'"HIDIdleTime"\s*=\s*(\d+)(?!\w)')
_CPU_SPEED_LIMIT_RE = re.compile(r"\bcpu_speed_limit\s*=\s*(\d+)\b")
_ERROR_PREFIX_RE = re.compile(r"^(?:error|unable|failed)\b")
_LEVEL_VALUE_RE = re.compile(r"(?:thermal|performance)\s+warning\s+level\s*(?:is|=|:)\s*(.+)$")
_NEGATED_LEVEL_RE = re.compile(
    r"\b(?:not|non|without)\b|\bno\s+(?:critical|sleeping|trapping|serious|heavy|moderate|fair|mild|limited|throttl)"
)
_CRITICAL_WORD_RE = re.compile(r"\b(?:critical|sleeping|trapping)\b")
_SERIOUS_WORD_RE = re.compile(r"\b(?:serious|heavy|moderate)\b")
_PERF_SERIOUS_WORD_RE = re.compile(r"\b(?:serious|heavy|moderate|limited|throttl)")
_FAIR_WORD_RE = re.compile(r"\b(?:fair|mild)\b")
_NOMINAL_WORD_RE = re.compile(r"\b(?:nominal|normal|none)\b")

PowerSource = Literal["ac", "battery", "unknown"]
ThermalState = Literal["nominal", "fair", "serious", "critical", "unknown"]

_THERMAL_MAP: dict[int, ThermalState] = {
    0: "nominal",
    1: "fair",
    2: "serious",
    3: "critical",
}
_THERMAL_RANK: dict[ThermalState, int] = {
    "nominal": 0,
    "fair": 1,
    "serious": 2,
    "critical": 3,
    "unknown": -1,
}
_VALID_THERMAL_STATES = frozenset(_THERMAL_RANK)

DiskReader = Callable[[str | Path], float | None]
MemoryReader = Callable[[], Mapping[str, Any] | None]
MemoryPressureReader = Callable[[], str | bool | None]
BatteryReader = Callable[[], str | None]
ThermalReader = Callable[[], ThermalState | str | None]
IdleReader = Callable[[], float | None]
PresenceReader = Callable[[], bool]


class PowerStatus(BaseModel):
    """Snapshot of machine readiness and parallelism limits for unattended runs."""

    can_start: bool
    can_start_local: bool
    max_parallel: int
    reason: str | None = None
    reasons: list[str] = Field(default_factory=list)
    summary: str
    disk_free_gb: float | None = None
    disk_floor_gb: float
    disk_low_path: str | None = None
    disk_readings: dict[str, float | None] = Field(default_factory=dict)
    power_source: PowerSource
    on_battery: bool
    battery_percent: int | None = None
    keep_awake_allowed: bool
    thermal_state: ThermalState
    memory_total_gb: float | None = None
    memory_used_gb: float | None = None
    memory_available_gb: float | None = None
    swap_used_gb: float | None = None
    memory_short: bool = False
    idle_seconds: float | None = None
    user_active: bool = False
    checked_at: str


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _floor_tenths(value: float) -> float:
    # Floor so readings just below a threshold never display as meeting it.
    return math.floor((max(0.0, value) + _EPS) * 10) / 10


def _floor_hundredths(value: float) -> float:
    return math.floor((max(0.0, value) + _EPS) * 100) / 100


def _valid_non_negative(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or number < 0.0:
        return None
    return number


def _safe_call(reader: Callable[[], Any]) -> Any:
    try:
        return reader()
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def statvfs_free_gb(path: str | Path) -> float | None:
    """Free space in GiB for the volume holding `path`, or None if unreadable."""
    try:
        current = Path(path).expanduser()
        while True:
            # Never walk past a broken symlink or off an unmounted /Volumes/<name> drive.
            if current.is_symlink() and not current.exists():
                return None
            if current.exists():
                break
            parent = current.parent
            if parent in (current, _VOLUMES_ROOT) or IS_LINUX and (parent.parent in _LINUX_VOLUMES or parent == Path("/mnt")):
                return None
            current = parent
        statvfs_fn = getattr(os, "statvfs", None)
        if statvfs_fn is not None:
            stat = statvfs_fn(current)
            if stat.f_frsize <= 0 or stat.f_bavail < 0:
                return None
            return (stat.f_bavail * stat.f_frsize) / float(GIB)
        return platform.disk_free_gb(current)
    except OSError:
        return None


def parse_pmset_batt(output: str | None) -> tuple[PowerSource, int | None]:
    """Parse `pmset -g batt` output into `(power_source, battery_percent)`."""
    if not output or not output.strip():
        return "unknown", None
    source: PowerSource = "unknown"
    source_match = _POWER_SOURCE_RE.search(output)
    if source_match:
        label = source_match.group(1).strip().lower()
        if "ac power" in label:
            source = "ac"
        elif "battery power" in label or "ups power" in label:
            source = "battery"
    batt_line = next(
        (line for line in output.splitlines() if "internalbattery" in line.lower()),
        None,
    )
    pct_target = batt_line if batt_line is not None else output
    pct_match = _PERCENT_RE.search(pct_target)
    percent: int | None = None
    if pct_match:
        candidate = int(pct_match.group(1))
        if 0 <= candidate <= 100:
            percent = candidate
    return source, percent


def _escalate_thermal(current: ThermalState, candidate: ThermalState) -> ThermalState:
    return candidate if _THERMAL_RANK[candidate] > _THERMAL_RANK[current] else current


def parse_pmset_therm(output: str | None) -> ThermalState:
    """Parse `pmset -g therm` output conservatively without false `critical` results."""
    if not output or not output.strip():
        return "unknown"
    saw_known = False
    saw_unknown_warning = False
    state: ThermalState = "nominal"
    for line in output.splitlines():
        low = line.strip().lower()
        if not low:
            continue
        if _ERROR_PREFIX_RE.search(low):
            if any(token in low for token in ("thermal", "performance", "cpu_speed_limit")):
                saw_unknown_warning = True
            continue
        if "thermal warning level" in low:
            if "no thermal warning level" in low:
                saw_known = True
                continue
            level_match = _LEVEL_VALUE_RE.search(low)
            level = level_match.group(1).strip() if level_match else ""
            if not level or _NEGATED_LEVEL_RE.search(level):
                saw_unknown_warning = True
            elif _CRITICAL_WORD_RE.search(level):
                return "critical"
            elif _SERIOUS_WORD_RE.search(level):
                saw_known = True
                state = _escalate_thermal(state, "serious")
            elif _FAIR_WORD_RE.search(level):
                saw_known = True
                state = _escalate_thermal(state, "fair")
            elif _NOMINAL_WORD_RE.search(level):
                saw_known = True
            else:
                saw_unknown_warning = True
        elif "performance warning level" in low:
            if "no performance warning level" in low:
                saw_known = True
                continue
            level_match = _LEVEL_VALUE_RE.search(low)
            level = level_match.group(1).strip() if level_match else ""
            if not level or _NEGATED_LEVEL_RE.search(level):
                saw_unknown_warning = True
            elif _CRITICAL_WORD_RE.search(level):
                return "critical"
            elif _PERF_SERIOUS_WORD_RE.search(level):
                saw_known = True
                state = _escalate_thermal(state, "serious")
            elif _NOMINAL_WORD_RE.search(level):
                saw_known = True
            else:
                saw_unknown_warning = True
        elif "no cpu power status" in low:
            saw_known = True
        elif speed_match := _CPU_SPEED_LIMIT_RE.search(low):
            limit = int(speed_match.group(1))
            if 0 <= limit <= 100:
                saw_known = True
                if limit < 80:
                    state = _escalate_thermal(state, "serious")
                elif limit < 100:
                    state = _escalate_thermal(state, "fair")
            else:
                saw_unknown_warning = True
    if not saw_known or (saw_unknown_warning and state in ("nominal", "fair")):
        return "unknown"
    return state


def parse_hid_idle(output: str | None) -> float | None:
    """Parse `ioreg -c IOHIDSystem` output and return idle seconds, or None if unreadable."""
    if not output:
        return None
    values = [int(match.group(1)) / _NS_PER_SECOND for match in _HID_IDLE_RE.finditer(output)]
    return min(values) if values else None


def read_process_info_thermal_state() -> ThermalState | None:
    """Read `NSProcessInfo.processInfo.thermalState` on macOS, or None if unavailable."""
    if sys.platform != "darwin":
        return None
    try:
        ctypes.CDLL("/System/Library/Frameworks/Foundation.framework/Foundation")
        objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
        for name in ("objc_getClass", "sel_registerName", "objc_autoreleasePoolPush"):
            getattr(objc, name).restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.argtypes = [ctypes.c_char_p]
        objc.objc_autoreleasePoolPop.argtypes = [ctypes.c_void_p]
        objc.objc_autoreleasePoolPop.restype = None

        def send(
            to: Any,
            sel: str,
            *args: Any,
            takes: tuple[Any, ...] = (),
            gives: Any = ctypes.c_void_p,
        ) -> Any:
            fn = ctypes.CFUNCTYPE(gives, ctypes.c_void_p, ctypes.c_void_p, *takes)(
                ("objc_msgSend", objc)
            )
            return fn(to, objc.sel_registerName(sel.encode()), *args)

        pool = objc.objc_autoreleasePoolPush()
        try:
            cls = objc.objc_getClass(b"NSProcessInfo")
            if not cls:
                return None
            info = send(cls, "processInfo")
            if not info:
                return None
            sel = objc.sel_registerName(b"thermalState")
            if not send(
                info,
                "respondsToSelector:",
                sel,
                takes=(ctypes.c_void_p,),
                gives=ctypes.c_bool,
            ):
                return None
            raw = send(info, "thermalState", gives=ctypes.c_long)
            return _THERMAL_MAP.get(int(raw))
        finally:
            objc.objc_autoreleasePoolPop(pool)
    except (OSError, AttributeError, ValueError):
        return None


def read_pmset_batt() -> str | None:
    if shutil.which("pmset"):
        return _run_short_cmd(["pmset", "-g", "batt"])
    win_power = on_linux.power() if IS_LINUX else platform.get_power_status()
    if win_power is None:
        return None
    source, percent = win_power
    if source == "ac":
        header = "Now drawing from 'AC Power'"
    elif source == "battery":
        header = "Now drawing from 'Battery Power'"
    else:
        return None
    if percent is not None:
        return f"{header}\n -InternalBattery-0\t{percent}%;"
    return header


def read_pmset_therm() -> str | None:
    if not shutil.which("pmset"):
        return None
    return _run_short_cmd(["pmset", "-g", "therm"])


def _windows_thermal_state() -> ThermalState:
    """Windows shows no temperatures. It shows how far it slows the processor down because of heat, like `CPU_Speed_Limit`
    of the Mac, and the same limits apply."""

    class About(ctypes.Structure):
        _fields_ = [
            (name, ctypes.c_ulong)
            for name in ("number", "most_mhz", "current_mhz", "limit_mhz", "deepest_idle", "current_idle")
        ]

    cores = (About * max(1, os.cpu_count() or 1))()
    processor_information = 11
    try:
        failed = ctypes.WinDLL("powrprof").CallNtPowerInformation(  # type: ignore[attr-defined]
            processor_information, None, 0, ctypes.byref(cores), ctypes.sizeof(cores)
        )
    except (OSError, AttributeError):
        return "unknown"
    limits = [core.limit_mhz * 100 // core.most_mhz for core in cores if core.most_mhz and core.limit_mhz]
    if failed or not limits:
        return "unknown"
    return parse_pmset_therm(f"CPU_Speed_Limit = {min(100, *limits)}")


def read_thermal_state() -> ThermalState:
    state = read_process_info_thermal_state()
    if state is not None:
        return state
    if IS_LINUX:
        return _normalize_thermal(on_linux.thermal_state())
    if sys.platform == "win32":
        return _windows_thermal_state()
    return parse_pmset_therm(read_pmset_therm())


def read_hid_idle_seconds() -> float | None:
    if shutil.which("ioreg"):
        return parse_hid_idle(_run_short_cmd(["ioreg", "-c", "IOHIDSystem", "-r", "-d", "1"]))
    if IS_LINUX:
        return on_linux.idle_seconds()
    return platform.get_idle_seconds()


def read_memory_pressure_level() -> str | None:
    if IS_LINUX:
        short = on_linux.is_memory_short()
        return None if short is None else "2" if short else "1"
    if shutil.which("sysctl"):
        return _run_short_cmd(["sysctl", "-n", "kern.memorystatus_vm_pressure_level"])
    high = platform.is_memory_pressure_high()
    if high is None:
        return None
    return "2" if high else "1"


def _interpret_memory_short(raw: object) -> bool:
    if isinstance(raw, bool):
        return raw
    if raw is None:
        return False
    return is_memory_short(str(raw).strip())


def _normalize_thermal(raw: object) -> ThermalState:
    if isinstance(raw, str):
        normalized = raw.strip().lower()
        if normalized in _VALID_THERMAL_STATES:
            return normalized  # type: ignore[return-value]
    return "unknown"


def _check_disks(
    paths: list[str],
    floor_gb: float,
    reader: DiskReader,
) -> tuple[dict[str, float | None], float | None, str | None, str | None]:
    readings: dict[str, float | None] = {}
    min_raw: float | None = None
    low_raw: float | None = None
    low_path: str | None = None
    unreadable_path: str | None = None
    for path in paths:
        try:
            raw = _valid_non_negative(reader(path))
        except (OSError, subprocess.SubprocessError, ValueError):
            raw = None
        if raw is None:
            readings[path] = None
            if unreadable_path is None:
                unreadable_path = path
            continue
        readings[path] = _floor_tenths(raw)
        if min_raw is None or raw < min_raw:
            min_raw = raw
        if raw < floor_gb and (low_raw is None or raw < low_raw):
            low_raw = raw
            low_path = path
    if low_raw is not None:
        return readings, _floor_tenths(low_raw), low_path, unreadable_path
    if unreadable_path is not None:
        return readings, None, None, unreadable_path
    free_gb = _floor_tenths(min_raw) if min_raw is not None else None
    return readings, free_gb, None, None


class PowerProbe:
    """Evaluates disk, AC power, thermal state, memory, and idle time with injectable readers."""

    def __init__(
        self,
        *,
        disk_reader: DiskReader | None = None,
        memory_reader: MemoryReader | None = None,
        memory_pressure_reader: MemoryPressureReader | None = None,
        battery_reader: BatteryReader | None = None,
        thermal_reader: ThermalReader | None = None,
        idle_reader: IdleReader | None = None,
        presence_reader: PresenceReader | None = None,
        now_iso: Callable[[], str] = _utc_now,
    ) -> None:
        self._disk_reader = disk_reader
        self._memory_reader = memory_reader
        self._memory_pressure_reader = memory_pressure_reader
        self._battery_reader = battery_reader
        self._thermal_reader = thermal_reader
        self._idle_reader = idle_reader
        self._presence_reader = presence_reader
        self._now_iso = now_iso

    def check(
        self,
        *,
        project_paths: Sequence[str | Path] = (),
        data_dir: str | Path | None = None,
        disk_floor_gb: float = NIGHT_DISK_FLOOR_GB,
        only_when_idle: bool = False,
        for_local: bool = False,
    ) -> PowerStatus:
        """Probe current resources and return gating decisions plus a plain summary."""
        if (
            isinstance(disk_floor_gb, bool)
            or not isinstance(disk_floor_gb, (int, float))
            or not math.isfinite(disk_floor_gb)
            or disk_floor_gb < 0.0
        ):
            raise ValueError("disk_floor_gb must be a non-negative finite number.")
        floor_gb = float(disk_floor_gb)

        base_dir = data_dir if data_dir is not None else get_db_path().parent
        unique_paths = list(dict.fromkeys([os.fspath(base_dir), *(os.fspath(p) for p in project_paths)]))
        disk_reader = self._disk_reader or statvfs_free_gb
        disk_readings, disk_free_gb, disk_low_path, disk_unreadable = _check_disks(
            unique_paths, floor_gb, disk_reader
        )

        batt_raw = _safe_call(self._battery_reader or read_pmset_batt)
        power_source, battery_percent = parse_pmset_batt(
            batt_raw if isinstance(batt_raw, str) else None
        )
        on_battery = power_source == "battery"
        keep_awake_allowed = power_source == "ac"

        thermal_raw = _safe_call(self._thermal_reader or read_thermal_state)
        thermal_state = _normalize_thermal(thermal_raw)

        mem_raw = _safe_call(self._memory_reader or get_memory_telemetry)
        mem = mem_raw if isinstance(mem_raw, Mapping) else {}
        mem_total = _valid_non_negative(mem.get("memory_total_gb"))
        mem_used = _valid_non_negative(mem.get("memory_used_gb"))
        mem_avail_raw = _valid_non_negative(mem.get("memory_available_gb"))
        swap_used = _valid_non_negative(mem.get("swap_used_gb"))

        has_explicit_pressure = (
            self._memory_pressure_reader is not None
            or "is_memory_short" in mem
            or "pressure_level" in mem
        )
        if self._memory_pressure_reader is not None:
            memory_short = _interpret_memory_short(_safe_call(self._memory_pressure_reader))
        elif "is_memory_short" in mem:
            memory_short = bool(mem.get("is_memory_short"))
        elif "pressure_level" in mem:
            memory_short = _interpret_memory_short(mem.get("pressure_level"))
        elif self._memory_reader is None:
            if swap_used is not None and swap_used > 0.0:
                memory_short = True
            else:
                # Skip sysctl when a test injects memory_reader without a pressure reader.
                memory_short = _interpret_memory_short(_safe_call(read_memory_pressure_level))
        else:
            memory_short = False
        if not has_explicit_pressure and swap_used is not None and swap_used > 0.0:
            memory_short = True

        idle_raw = _valid_non_negative(_safe_call(self._idle_reader or read_hid_idle_seconds))
        presence_active = bool(_safe_call(self._presence_reader)) if self._presence_reader else False
        user_active = presence_active or (idle_raw is not None and idle_raw < IDLE_PARALLEL_SECONDS)

        pause_reasons: list[str] = []
        cap_reasons: list[str] = []
        can_start_local = True
        memory_part: str | None = None

        if disk_low_path is not None and disk_free_gb is not None:
            pause_reasons.append(words.night_disk_low(disk_free_gb, floor_gb))
        if disk_unreadable is not None:
            pause_reasons.append(words.NIGHT_DISK_UNREADABLE)

        if on_battery:
            pause_reasons.append(words.night_on_battery(battery_percent))
        elif power_source == "unknown":
            cap_reasons.append(words.NIGHT_POWER_UNKNOWN)

        if thermal_state == "critical":
            pause_reasons.append(words.NIGHT_THERMAL_CRITICAL)
        elif thermal_state == "serious":
            cap_reasons.append(words.NIGHT_THERMAL_SERIOUS)
        elif thermal_state == "unknown":
            cap_reasons.append(words.NIGHT_THERMAL_UNKNOWN)

        if mem_avail_raw is None:
            memory_part = words.NIGHT_MEMORY_PART_UNKNOWN
            cap_reasons.append(words.NIGHT_MEMORY_UNKNOWN)
        elif mem_avail_raw < MEMORY_PAUSE_LOCAL_GB:
            can_start_local = False
            memory_part = words.night_memory_label(_floor_tenths(mem_avail_raw))
            if for_local:
                pause_reasons.append(words.NIGHT_LOW_MEMORY)
            else:
                cap_reasons.append(words.NIGHT_LOW_MEMORY_LOCAL_PAUSED)
        elif mem_avail_raw < MEMORY_CAP_ONE_GB or memory_short:
            memory_part = words.night_memory_label(_floor_tenths(mem_avail_raw))
            cap_reasons.append(words.NIGHT_MEMORY_TIGHT)

        if user_active:
            if only_when_idle:
                pause_reasons.append(words.NIGHT_MAC_IN_USE)
            else:
                cap_reasons.append(words.NIGHT_MAC_IN_USE_ONE)
        elif idle_raw is None:
            if only_when_idle:
                pause_reasons.append(words.NIGHT_IDLE_UNREADABLE)
            else:
                cap_reasons.append(words.NIGHT_IDLE_UNKNOWN)

        reasons = [*pause_reasons, *cap_reasons]
        if pause_reasons:
            can_start = False
            can_start_local = False
            max_parallel = 0
            reason: str | None = pause_reasons[0]
        else:
            can_start = True
            max_parallel = MAX_PARALLEL_ACTIVE if cap_reasons else MAX_PARALLEL_IDLE
            reason = cap_reasons[0] if cap_reasons else None

        power_part = (
            words.night_battery_label(battery_percent)
            if on_battery
            else words.NIGHT_POWER_LABELS[power_source]
        )
        thermal_part = words.NIGHT_THERMAL_LABELS[thermal_state]
        if user_active:
            activity_part = words.NIGHT_ACTIVITY_IN_USE
        elif idle_raw is not None:
            activity_part = words.night_idle_label(idle_raw)
        else:
            activity_part = words.NIGHT_ACTIVITY_UNKNOWN

        summary = words.night_power_summary(
            disk_free_gb,
            floor_gb,
            power_part,
            thermal_part,
            activity_part,
            memory_part=memory_part,
        )

        return PowerStatus(
            can_start=can_start,
            can_start_local=can_start_local,
            max_parallel=max_parallel,
            reason=reason,
            reasons=reasons,
            summary=summary,
            disk_free_gb=disk_free_gb,
            disk_floor_gb=floor_gb,
            disk_low_path=disk_low_path,
            disk_readings=disk_readings,
            power_source=power_source,
            on_battery=on_battery,
            battery_percent=battery_percent,
            keep_awake_allowed=keep_awake_allowed,
            thermal_state=thermal_state,
            memory_total_gb=_floor_hundredths(mem_total) if mem_total is not None else None,
            memory_used_gb=_floor_hundredths(mem_used) if mem_used is not None else None,
            memory_available_gb=_floor_hundredths(mem_avail_raw) if mem_avail_raw is not None else None,
            swap_used_gb=_floor_hundredths(swap_used) if swap_used is not None else None,
            memory_short=memory_short,
            idle_seconds=_floor_tenths(idle_raw) if idle_raw is not None else None,
            user_active=user_active,
            checked_at=self._now_iso(),
        )


def probe_power(
    *,
    project_paths: Sequence[str | Path] = (),
    data_dir: str | Path | None = None,
    disk_floor_gb: float = NIGHT_DISK_FLOOR_GB,
    only_when_idle: bool = False,
    for_local: bool = False,
    disk_reader: DiskReader | None = None,
    memory_reader: MemoryReader | None = None,
    memory_pressure_reader: MemoryPressureReader | None = None,
    battery_reader: BatteryReader | None = None,
    thermal_reader: ThermalReader | None = None,
    idle_reader: IdleReader | None = None,
    presence_reader: PresenceReader | None = None,
    now_iso: Callable[[], str] = _utc_now,
) -> PowerStatus:
    """Convenience wrapper around `PowerProbe.check`."""
    return PowerProbe(
        disk_reader=disk_reader,
        memory_reader=memory_reader,
        memory_pressure_reader=memory_pressure_reader,
        battery_reader=battery_reader,
        thermal_reader=thermal_reader,
        idle_reader=idle_reader,
        presence_reader=presence_reader,
        now_iso=now_iso,
    ).check(
        project_paths=project_paths,
        data_dir=data_dir,
        disk_floor_gb=disk_floor_gb,
        only_when_idle=only_when_idle,
        for_local=for_local,
    )
