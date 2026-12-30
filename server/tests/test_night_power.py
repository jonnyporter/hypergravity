"""Tests for the shared night-shift and rules power, disk, thermal, memory, and idle probe."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from hypergravity_server import night_power, words
from hypergravity_server.night_power import (
    NIGHT_DISK_FLOOR_GB,
    RULES_DISK_FLOOR_GB,
    PowerProbe,
    parse_hid_idle,
    parse_pmset_batt,
    parse_pmset_therm,
    probe_power,
    read_process_info_thermal_state,
    read_thermal_state,
    statvfs_free_gb,
)

STAMP = "2026-12-27T03:00:00Z"
AC_OUTPUT = (
    "Now drawing from 'AC Power'\n"
    " -InternalBattery-0 (id=1234567)\t100%; charged; 0:00 remaining present: true"
)
BATTERY_OUTPUT = (
    "Now drawing from 'Battery Power'\n"
    " -InternalBattery-0 (id=1234567)\t72%; discharging; 5:12 remaining present: true"
)
HEALTHY_MEM: dict[str, Any] = {
    "memory_total_gb": 36.0,
    "memory_used_gb": 19.6,
    "memory_available_gb": 16.4,
    "swap_used_gb": 0.0,
}


def _probe(**overrides: Any) -> night_power.PowerStatus:
    defaults: dict[str, Any] = {
        "data_dir": "/data",
        "project_paths": ["/work/harbor-api"],
        "disk_floor_gb": NIGHT_DISK_FLOOR_GB,
        "disk_reader": lambda _: 42.1,
        "memory_reader": lambda: HEALTHY_MEM,
        "battery_reader": lambda: AC_OUTPUT,
        "thermal_reader": lambda: "nominal",
        "idle_reader": lambda: 720.0,
        "presence_reader": lambda: False,
        "now_iso": lambda: STAMP,
    }
    defaults.update(overrides)
    return probe_power(**defaults)


def test_healthy_probe_allows_two_parallel_tasks_and_exact_summary() -> None:
    status = _probe()
    assert status.can_start is True
    assert status.can_start_local is True
    assert status.max_parallel == 2
    assert status.reason is None
    assert status.reasons == []
    assert status.summary == "42.1 GB free disk space (minimum 5.0 GB), plugged in, cool, idle 12 min"
    assert status.power_source == "ac"
    assert status.on_battery is False
    assert status.battery_percent == 100
    assert status.keep_awake_allowed is True
    assert status.thermal_state == "nominal"
    assert status.memory_available_gb == 16.4
    assert status.memory_short is False
    assert status.idle_seconds == 720.0
    assert status.user_active is False
    assert status.checked_at == STAMP
    dumped = status.model_dump()
    assert dumped["can_start"] is True
    assert dumped["max_parallel"] == 2


def test_disk_floors_multi_path_minimum_and_truncation() -> None:
    assert NIGHT_DISK_FLOOR_GB == 5.0
    assert RULES_DISK_FLOOR_GB == 2.0

    # Night floor pauses at 3.5 GB while rules floor allows it.
    night_status = _probe(disk_reader=lambda _: 3.5, disk_floor_gb=NIGHT_DISK_FLOOR_GB)
    assert night_status.can_start is False
    assert night_status.max_parallel == 0
    assert night_status.disk_free_gb == 3.5
    assert night_status.reason == "Free disk space fell to 3.5 GB, minimum is 5.0 GB."

    rules_status = _probe(disk_reader=lambda _: 3.5, disk_floor_gb=RULES_DISK_FLOOR_GB)
    assert rules_status.can_start is True
    assert rules_status.max_parallel == 2

    # Checks both data dir and each unique project root, picking the lowest free volume.
    seen: list[str] = []
    readings = {"/data": 12.0, "/work/a": 4.84, "/work/b": 4.2, "/work/c": 9.0}

    def reader(path: str | Path) -> float | None:
        key = os.fspath(path)
        seen.append(key)
        return readings[key]

    multi = _probe(
        data_dir="/data",
        project_paths=["/work/a", "/work/b", "/work/a", "/work/c"],
        disk_reader=reader,
    )
    assert seen == ["/data", "/work/a", "/work/b", "/work/c"]
    assert multi.can_start is False
    assert multi.disk_low_path == "/work/b"
    assert multi.disk_free_gb == 4.2
    assert multi.disk_readings == {"/data": 12.0, "/work/a": 4.8, "/work/b": 4.2, "/work/c": 9.0}
    assert multi.reason == "Free disk space fell to 4.2 GB, minimum is 5.0 GB."

    # Values just under the floor never display as meeting it.
    under = _probe(disk_reader=lambda _: 4.96)
    assert under.can_start is False
    assert under.disk_free_gb == 4.9
    assert under.reason == "Free disk space fell to 4.9 GB, minimum is 5.0 GB."

    exact = _probe(disk_reader=lambda _: 5.0)
    assert exact.can_start is True
    assert exact.disk_free_gb == 5.0

    # Data dir alone can block even when project root has room.
    data_low = _probe(
        data_dir="/data",
        project_paths=["/work/a"],
        disk_reader=lambda p: 4.8 if os.fspath(p) == "/data" else 50.0,
    )
    assert data_low.can_start is False
    assert data_low.disk_low_path == "/data"
    assert data_low.reason == "Free disk space fell to 4.8 GB, minimum is 5.0 GB."

    # Readings a single byte or sub-nanogigabyte below the floor display strictly below it.
    tiny_under = _probe(disk_reader=lambda _: 5.0 - 5e-10, disk_floor_gb=5.0)
    assert tiny_under.can_start is False
    assert tiny_under.disk_free_gb == 4.9
    assert tiny_under.reason == "Free disk space fell to 4.9 GB, minimum is 5.0 GB."

    # Non-tenth floors keep their decimals instead of rounding onto the displayed free space.
    floor_96 = _probe(disk_reader=lambda _: 4.95, disk_floor_gb=4.96)
    assert floor_96.can_start is False
    assert floor_96.disk_free_gb == 4.9
    assert floor_96.reason == "Free disk space fell to 4.9 GB, minimum is 4.96 GB."
    assert "minimum 4.96 GB" in floor_96.summary

    floor_91 = _probe(disk_reader=lambda _: 4.90, disk_floor_gb=4.91)
    assert floor_91.can_start is False
    assert floor_91.disk_free_gb == 4.9
    assert floor_91.reason == "Free disk space fell to 4.9 GB, minimum is 4.91 GB."
    assert "minimum 4.91 GB" in floor_91.summary


def test_mixed_readable_and_unreadable_disks() -> None:
    healthy_and_offline = _probe(
        data_dir="/data",
        project_paths=["/work/offline"],
        disk_reader=lambda p: 42.0 if os.fspath(p) == "/data" else None,
    )
    assert healthy_and_offline.can_start is False
    assert healthy_and_offline.disk_free_gb is None
    assert healthy_and_offline.disk_low_path is None
    assert healthy_and_offline.disk_readings == {"/data": 42.0, "/work/offline": None}
    assert healthy_and_offline.reason == words.NIGHT_DISK_UNREADABLE
    assert "Free disk space unknown (minimum 5.0 GB)" in healthy_and_offline.summary

    low_and_offline = _probe(
        data_dir="/data",
        project_paths=["/work/offline"],
        disk_reader=lambda p: 4.2 if os.fspath(p) == "/data" else None,
    )
    assert low_and_offline.can_start is False
    assert low_and_offline.disk_free_gb == 4.2
    assert low_and_offline.disk_low_path == "/data"
    assert low_and_offline.reason == "Free disk space fell to 4.2 GB, minimum is 5.0 GB."
    assert low_and_offline.reasons == [
        "Free disk space fell to 4.2 GB, minimum is 5.0 GB.",
        words.NIGHT_DISK_UNREADABLE,
    ]


@pytest.mark.parametrize("bad_value", [None, -1.0, float("nan"), float("inf"), True])
def test_unreadable_or_invalid_disk_pauses_without_false_zero(bad_value: Any) -> None:
    status = _probe(disk_reader=lambda _: bad_value)
    assert status.can_start is False
    assert status.can_start_local is False
    assert status.max_parallel == 0
    assert status.disk_free_gb is None
    assert status.disk_low_path is None
    assert status.reason == words.NIGHT_DISK_UNREADABLE
    assert "0 GB" not in (status.reason or "")


def test_disk_reader_exception_and_invalid_floor() -> None:
    def boom(_: str | Path) -> float:
        raise OSError("disk offline")

    status = _probe(disk_reader=boom)
    assert status.can_start is False
    assert status.disk_free_gb is None
    assert status.reason == words.NIGHT_DISK_UNREADABLE

    for bad_floor in (-0.1, float("nan"), float("inf"), True):
        with pytest.raises(ValueError):
            _probe(disk_floor_gb=bad_floor)


def test_statvfs_free_gb_uses_os_statvfs_and_walks_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorded: list[Path] = []

    class FakeStat:
        f_bavail = 2048
        f_frsize = 1024 * 1024  # 2 GiB

    def fake_statvfs(path: Path) -> FakeStat:
        recorded.append(path)
        return FakeStat()

    monkeypatch.setattr(night_power.os, "statvfs", fake_statvfs, raising=False)
    missing_child = tmp_path / "does" / "not" / "exist"
    assert statvfs_free_gb(missing_child) == 2.0
    assert recorded == [tmp_path]

    def fail_statvfs(_: Path) -> Any:
        raise OSError("unavailable")

    monkeypatch.setattr(night_power.os, "statvfs", fail_statvfs, raising=False)
    assert statvfs_free_gb(tmp_path) is None


def test_statvfs_free_gb_rejects_broken_symlink_and_unmounted_volume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    called = False

    def spy_statvfs(_: Path) -> Any:
        nonlocal called
        called = True
        raise AssertionError("statvfs must not probe parent volume")

    monkeypatch.setattr(night_power.os, "statvfs", spy_statvfs, raising=False)

    broken = tmp_path / "broken-project"
    broken.symlink_to(tmp_path / "missing-target")
    assert statvfs_free_gb(broken) is None
    assert statvfs_free_gb(broken / "nested") is None
    assert statvfs_free_gb("/Volumes/UnmountedDriveForTest/harbor-api") is None
    assert statvfs_free_gb("/Volumes/UnmountedDriveForTest") is None
    assert called is False


def test_parse_pmset_batt_cases() -> None:
    assert parse_pmset_batt(AC_OUTPUT) == ("ac", 100)
    assert parse_pmset_batt("Now drawing from 'AC Power'") == ("ac", None)
    assert parse_pmset_batt(BATTERY_OUTPUT) == ("battery", 72)
    assert parse_pmset_batt(
        "Now drawing from 'Battery Power'\n -InternalBattery-0\t0%; discharging"
    ) == ("battery", 0)
    assert parse_pmset_batt("Now drawing from 'Battery Power'") == ("battery", None)
    assert parse_pmset_batt(
        "Now drawing from 'UPS Power'\n"
        " -UPS-0\t40%; discharging\n"
        " -InternalBattery-0\t85%; discharging"
    ) == ("battery", 85)
    assert parse_pmset_batt("Now drawing from 'UPS Power'\n -UPS-0\t40%; discharging") == (
        "battery",
        40,
    )
    assert parse_pmset_batt("Now drawing from 'AC Power'\n -InternalBattery-0\t150%; charged") == (
        "ac",
        None,
    )
    assert parse_pmset_batt(" -InternalBattery-0\t72%; discharging") == ("unknown", 72)
    assert parse_pmset_batt(None) == ("unknown", None)
    assert parse_pmset_batt("   ") == ("unknown", None)
    assert parse_pmset_batt("Unable to determine power source") == ("unknown", None)


def test_battery_gating_and_unknown_power_caps_at_one() -> None:
    on_batt = _probe(battery_reader=lambda: BATTERY_OUTPUT)
    assert on_batt.can_start is False
    assert on_batt.can_start_local is False
    assert on_batt.max_parallel == 0
    assert on_batt.on_battery is True
    assert on_batt.battery_percent == 72
    assert on_batt.keep_awake_allowed is False
    assert on_batt.reason == "Computer unplugged, battery at 72%."
    assert "battery 72%" in on_batt.summary

    zero_batt = _probe(
        battery_reader=lambda: "Now drawing from 'Battery Power'\n -InternalBattery-0\t0%; discharging"
    )
    assert zero_batt.can_start is False
    assert zero_batt.battery_percent == 0
    assert zero_batt.reason == "Computer unplugged, battery at 0%."

    no_pct = _probe(battery_reader=lambda: "Now drawing from 'Battery Power'")
    assert no_pct.can_start is False
    assert no_pct.reason == "Computer unplugged, running on battery."

    desktop = _probe(battery_reader=lambda: "Now drawing from 'AC Power'")
    assert desktop.can_start is True
    assert desktop.max_parallel == 2
    assert desktop.keep_awake_allowed is True
    assert desktop.battery_percent is None

    unknown = _probe(battery_reader=lambda: "unparseable output")
    assert unknown.can_start is True
    assert unknown.max_parallel == 1
    assert unknown.on_battery is False
    assert unknown.keep_awake_allowed is False
    assert unknown.power_source == "unknown"
    assert unknown.reason == words.NIGHT_POWER_UNKNOWN

    def fail_batt() -> str:
        raise OSError("pmset missing")

    failed = _probe(battery_reader=fail_batt)
    assert failed.can_start is True
    assert failed.max_parallel == 1
    assert failed.power_source == "unknown"


def test_parse_pmset_therm_conservative_handling() -> None:
    apple_silicon = (
        "Note: No thermal warning level has been recorded\n"
        "Note: No performance warning level has been recorded\n"
        "Note: No CPU power status has been recorded\n"
    )
    assert parse_pmset_therm(apple_silicon) == "nominal"

    intel_ok = (
        "Note: No thermal warning level has been recorded\n"
        "CPU_Scheduler_Limit = 100\n"
        "CPU_Speed_Limit = 100\n"
    )
    assert parse_pmset_therm(intel_ok) == "nominal"
    assert parse_pmset_therm("CPU_Speed_Limit = 90\n") == "fair"
    assert parse_pmset_therm("CPU_Speed_Limit = 50\n") == "serious"
    assert parse_pmset_therm("Note: Thermal warning level is Moderate\n") == "serious"
    assert parse_pmset_therm("Note: Thermal warning level is Heavy\n") == "serious"
    assert parse_pmset_therm("Note: Thermal warning level is Trapping\n") == "critical"
    assert parse_pmset_therm("Note: Thermal warning level is Critical\n") == "critical"
    assert parse_pmset_therm("Note: Performance warning level is Limited\n") == "serious"
    assert parse_pmset_therm("Note: Performance warning level is Critical\n") == "critical"

    # Missing, empty, or unrecognized output never claims critical erroneously.
    assert parse_pmset_therm(None) == "unknown"
    assert parse_pmset_therm("") == "unknown"
    assert parse_pmset_therm("permission denied") == "unknown"
    assert parse_pmset_therm("critical error opening power manager") == "unknown"
    assert parse_pmset_therm("Note: Thermal warning level is FutureLevel\n") == "unknown"
    assert (
        parse_pmset_therm(
            "Note: No thermal warning level has been recorded\n"
            "Note: Thermal warning level is FutureLevel\n"
        )
        == "unknown"
    )
    assert parse_pmset_therm("CPU_Speed_Limit = 150\n") == "unknown"
    assert parse_pmset_therm("Note: Thermal warning level is Not Critical\n") == "unknown"
    assert parse_pmset_therm("Note: Thermal warning level is Not Serious\n") == "unknown"
    assert parse_pmset_therm("Note: Performance warning level is Not Limited\n") == "unknown"
    assert parse_pmset_therm("Error reading thermal warning level: critical failure\n") == "unknown"
    assert (
        parse_pmset_therm(
            "Error reading thermal warning level: critical failure\n"
            "Note: No CPU power status has been recorded\n"
        )
        == "unknown"
    )


def test_thermal_gating_and_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    serious = _probe(thermal_reader=lambda: "serious")
    assert serious.can_start is True
    assert serious.max_parallel == 1
    assert serious.thermal_state == "serious"
    assert serious.reason == words.NIGHT_THERMAL_SERIOUS
    assert "warm" in serious.summary

    critical = _probe(thermal_reader=lambda: "critical")
    assert critical.can_start is False
    assert critical.can_start_local is False
    assert critical.max_parallel == 0
    assert critical.reason == "Computer too warm, waiting to cool down."

    for raw in ("Critical", "critical\n"):
        padded = _probe(thermal_reader=lambda r=raw: r)
        assert padded.thermal_state == "critical"
        assert padded.can_start is False
        assert padded.max_parallel == 0
        assert padded.reason == "Computer too warm, waiting to cool down."

    assert _probe(thermal_reader=lambda: "  Serious  ").max_parallel == 1

    unknown = _probe(thermal_reader=lambda: "bogus")
    assert unknown.can_start is True
    assert unknown.max_parallel == 1
    assert unknown.thermal_state == "unknown"
    assert unknown.reason == words.NIGHT_THERMAL_UNKNOWN

    monkeypatch.setattr(night_power, "read_process_info_thermal_state", lambda: "fair")
    monkeypatch.setattr(night_power, "read_pmset_therm", lambda: "critical")
    assert read_thermal_state() == "fair"

    monkeypatch.setattr(night_power, "read_process_info_thermal_state", lambda: None)
    monkeypatch.setattr(night_power, "read_pmset_therm", lambda: "unexpected")
    monkeypatch.setattr(night_power, "IS_LINUX", False)
    monkeypatch.setattr(night_power.sys, "platform", "darwin")
    assert read_thermal_state() == "unknown"

    monkeypatch.setattr(night_power.sys, "platform", "linux")
    assert read_process_info_thermal_state() is None


def test_memory_thresholds_pressure_and_local_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    tight = _probe(memory_reader=lambda: {**HEALTHY_MEM, "memory_available_gb": 5.9})
    assert tight.can_start is True
    assert tight.can_start_local is True
    assert tight.max_parallel == 1
    assert tight.reason == words.NIGHT_MEMORY_TIGHT

    swap_short = _probe(memory_reader=lambda: {**HEALTHY_MEM, "swap_used_gb": 1.2})
    assert swap_short.can_start is True
    assert swap_short.memory_short is True
    assert swap_short.max_parallel == 1

    flag_short = _probe(memory_reader=lambda: {**HEALTHY_MEM, "is_memory_short": True})
    assert flag_short.can_start is True
    assert flag_short.memory_short is True
    assert flag_short.max_parallel == 1

    pressure_short = _probe(memory_pressure_reader=lambda: "2")
    assert pressure_short.can_start is True
    assert pressure_short.memory_short is True
    assert pressure_short.max_parallel == 1

    pressure_normal = _probe(memory_pressure_reader=lambda: "1")
    assert pressure_normal.can_start is True
    assert pressure_normal.memory_short is False
    assert pressure_normal.max_parallel == 2

    # Explicit pressure result wins over swap_used_gb > 0.
    explicit_reader_ok = _probe(
        memory_reader=lambda: {**HEALTHY_MEM, "swap_used_gb": 1.2},
        memory_pressure_reader=lambda: "1",
    )
    assert explicit_reader_ok.memory_short is False
    assert explicit_reader_ok.max_parallel == 2

    explicit_flag_ok = _probe(
        memory_reader=lambda: {**HEALTHY_MEM, "swap_used_gb": 1.2, "is_memory_short": False}
    )
    assert explicit_flag_ok.memory_short is False
    assert explicit_flag_ok.max_parallel == 2

    explicit_level_ok = _probe(
        memory_reader=lambda: {**HEALTHY_MEM, "swap_used_gb": 1.2, "pressure_level": "1"}
    )
    assert explicit_level_ok.memory_short is False
    assert explicit_level_ok.max_parallel == 2

    # Under 3 GB pauses local-model tasks without blocking non-local runs unless requested.
    low_remote = _probe(
        memory_reader=lambda: {**HEALTHY_MEM, "memory_available_gb": 2.99},
        for_local=False,
    )
    assert low_remote.can_start is True
    assert low_remote.can_start_local is False
    assert low_remote.max_parallel == 1
    assert low_remote.memory_available_gb == 2.99
    assert low_remote.reason == words.NIGHT_LOW_MEMORY_LOCAL_PAUSED
    assert "2.9 GB memory free" in low_remote.summary

    low_local = _probe(
        memory_reader=lambda: {**HEALTHY_MEM, "memory_available_gb": 2.5},
        for_local=True,
    )
    assert low_local.can_start is False
    assert low_local.can_start_local is False
    assert low_local.max_parallel == 0
    assert low_local.reason == "Low memory, waiting to start the next task."

    unreadable = _probe(memory_reader=lambda: {"memory_available_gb": True})
    assert unreadable.can_start is True
    assert unreadable.max_parallel == 1
    assert unreadable.memory_available_gb is None
    assert unreadable.reason == words.NIGHT_MEMORY_UNKNOWN

    # Injecting memory_reader without pressure reader must not call sysctl.
    called_pressure = False

    def fail_pressure() -> str | None:
        nonlocal called_pressure
        called_pressure = True
        return "4"

    monkeypatch.setattr(night_power, "read_memory_pressure_level", fail_pressure)
    hermetic = _probe()
    assert hermetic.max_parallel == 2
    assert called_pressure is False

    # Default path skips read_memory_pressure_level when swap_used_gb is already positive.
    monkeypatch.setattr(
        night_power, "get_memory_telemetry", lambda: {**HEALTHY_MEM, "swap_used_gb": 1.5}
    )
    default_swap = PowerProbe(
        disk_reader=lambda _: 20.0,
        battery_reader=lambda: AC_OUTPUT,
        thermal_reader=lambda: "nominal",
        idle_reader=lambda: 600.0,
        now_iso=lambda: STAMP,
    ).check(data_dir="/data")
    assert default_swap.memory_short is True
    assert default_swap.max_parallel == 1
    assert called_pressure is False


def test_parse_hid_idle_and_activity_gating() -> None:
    single = '  |   "HIDIdleTime" = 742000000000\n'
    assert parse_hid_idle(single) == 742.0
    assert parse_hid_idle('  "HIDIdleTime" = 0\n') == 0.0
    multi = '"HIDIdleTime" = 600000000000\n"HIDIdleTime" = 120000000000\n'
    assert parse_hid_idle(multi) == 120.0
    assert parse_hid_idle('"HIDIdleTime" = 0x10\n') is None
    assert parse_hid_idle('"HIDIdleTime" = -1\n') is None
    assert parse_hid_idle("") is None
    assert parse_hid_idle(None) is None

    active = _probe(idle_reader=lambda: 299.9, only_when_idle=False)
    assert active.user_active is True
    assert active.can_start is True
    assert active.max_parallel == 1
    assert active.reason == words.NIGHT_MAC_IN_USE_ONE
    assert "in use" in active.summary

    wait_idle = _probe(idle_reader=lambda: 0.0, only_when_idle=True)
    assert wait_idle.user_active is True
    assert wait_idle.can_start is False
    assert wait_idle.max_parallel == 0
    assert wait_idle.idle_seconds == 0.0
    assert wait_idle.reason == words.NIGHT_MAC_IN_USE

    presence_active = _probe(idle_reader=lambda: 900.0, presence_reader=lambda: True)
    assert presence_active.user_active is True
    assert presence_active.max_parallel == 1

    unknown_idle = _probe(idle_reader=lambda: None, only_when_idle=False)
    assert unknown_idle.can_start is True
    assert unknown_idle.max_parallel == 1
    assert unknown_idle.reason == words.NIGHT_IDLE_UNKNOWN

    unknown_idle_wait = _probe(idle_reader=lambda: float("nan"), only_when_idle=True)
    assert unknown_idle_wait.can_start is False
    assert unknown_idle_wait.max_parallel == 0
    assert unknown_idle_wait.reason == words.NIGHT_IDLE_UNREADABLE


def test_combined_reasons_and_default_wiring(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    combined = _probe(
        disk_reader=lambda _: 4.8,
        battery_reader=lambda: BATTERY_OUTPUT,
        thermal_reader=lambda: "critical",
    )
    assert combined.can_start is False
    assert combined.max_parallel == 0
    assert combined.reason == "Free disk space fell to 4.8 GB, minimum is 5.0 GB."
    assert combined.reasons == [
        "Free disk space fell to 4.8 GB, minimum is 5.0 GB.",
        "Computer unplugged, battery at 72%.",
        "Computer too warm, waiting to cool down.",
    ]

    # Cap reasons accumulate without blocking remote starts.
    capped = _probe(
        thermal_reader=lambda: "serious",
        memory_reader=lambda: {**HEALTHY_MEM, "memory_available_gb": 2.4},
        for_local=False,
    )
    assert capped.can_start is True
    assert capped.can_start_local is False
    assert capped.max_parallel == 1
    assert capped.reasons == [words.NIGHT_THERMAL_SERIOUS, words.NIGHT_LOW_MEMORY_LOCAL_PAUSED]

    # Default readers wire into get_db_path, statvfs, get_memory_telemetry, and command helpers.
    fake_db = tmp_path / "hypergravity.db"
    checked_disk_paths: list[Path] = []
    monkeypatch.setattr(night_power, "get_db_path", lambda: fake_db)
    monkeypatch.setattr(night_power, "get_memory_telemetry", lambda: HEALTHY_MEM)
    monkeypatch.setattr(night_power, "read_memory_pressure_level", lambda: "1")
    monkeypatch.setattr(night_power, "read_pmset_batt", lambda: AC_OUTPUT)
    monkeypatch.setattr(night_power, "read_thermal_state", lambda: "nominal")
    monkeypatch.setattr(night_power, "read_hid_idle_seconds", lambda: 600.0)

    class FakeStat:
        f_bavail = 10 * 1024
        f_frsize = 1024 * 1024

    def fake_statvfs(path: Path) -> FakeStat:
        checked_disk_paths.append(path)
        return FakeStat()

    monkeypatch.setattr(night_power.os, "statvfs", fake_statvfs, raising=False)
    status = PowerProbe(now_iso=lambda: STAMP).check()
    assert checked_disk_paths == [tmp_path]
    assert status.can_start is True
    assert status.max_parallel == 2
    assert status.disk_free_gb == 10.0
    assert status.summary == "10.0 GB free disk space (minimum 5.0 GB), plugged in, cool, idle 10 min"


    # Voice checks on drafted lines.
    for text in (
        combined.summary,
        *combined.reasons,
        *capped.reasons,
        words.NIGHT_DISK_UNREADABLE,
        words.NIGHT_LOW_MEMORY_LOCAL_PAUSED,
        words.NIGHT_POWER_UNKNOWN,
        words.NIGHT_THERMAL_UNKNOWN,
        words.NIGHT_MEMORY_UNKNOWN,
        words.NIGHT_MAC_IN_USE,
        words.NIGHT_IDLE_UNREADABLE,
    ):
        assert "\u2014" not in text
        assert "--" not in text
        assert "!" not in text
        assert "'" not in text


def test_idle_time_says_no_seconds() -> None:
    assert words.night_idle_label(3169) == words.night_idle_label(3120)
