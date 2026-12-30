"""What Linux says about its power, its heat and its people, read from files that look like its own."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from hypergravity_server import model_memory, night_power, on_linux, plan_limits


def files(folder: Path, **said: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in said.items():
        (folder / name).write_text(text + "\n", encoding="utf-8")


@pytest.fixture
def sys_class(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(on_linux, "SYS", tmp_path / "class")
    monkeypatch.setattr(on_linux, "PROC", tmp_path / "proc")
    return tmp_path / "class"


def test_power_of_a_laptop_a_desktop_and_a_mouse(sys_class: Path) -> None:
    supplies = sys_class / "power_supply"
    assert on_linux.power() is None
    supplies.mkdir(parents=True)
    assert on_linux.power() == ("ac", None)
    files(supplies / "hidpp_battery_0", type="Battery", scope="Device", capacity="5", status="Discharging")
    assert on_linux.power() == ("ac", None)

    files(supplies / "BAT0", type="Battery", capacity="64", status="Discharging")
    files(supplies / "AC", type="Mains", online="0")
    assert on_linux.power() == ("battery", 64)
    files(supplies / "AC", online="1")
    files(supplies / "BAT0", status="Charging")
    assert on_linux.power() == ("ac", 64)


def test_heat_is_held_against_the_limits_of_each_part(sys_class: Path) -> None:
    assert on_linux.thermal_state() is None
    zone = sys_class / "thermal" / "thermal_zone0"
    files(zone, temp="61000", trip_point_0_type="critical", trip_point_0_temp="100000", trip_point_1_type="hot", trip_point_1_temp="95000")
    files(sys_class / "thermal" / "thermal_zone1", temp="-274000", trip_point_0_type="critical", trip_point_0_temp="0")
    assert on_linux.thermal_state() == "nominal"
    files(zone, temp="96000")
    assert on_linux.thermal_state() == "serious"
    files(zone, temp="100000")
    assert on_linux.thermal_state() == "critical"


def test_memory_is_short_when_programs_wait_for_it(sys_class: Path) -> None:
    assert on_linux.is_memory_short() is None
    pressure = "some avg10=0.00 avg60={} avg300=0.00 total=0\nfull avg10=0.00 avg60=90.00 avg300=0.00 total=0"
    files(on_linux.PROC / "pressure", memory=pressure.format("1.20"))
    assert on_linux.is_memory_short() is False
    files(on_linux.PROC / "pressure", memory=pressure.format("23.10"))
    assert on_linux.is_memory_short() is True


def test_idle_time_and_clock_come_from_the_desktop(monkeypatch: pytest.MonkeyPatch) -> None:
    said: dict[str, str | None] = {}
    monkeypatch.setattr(on_linux.shutil, "which", lambda name: name if name in said else None)
    monkeypatch.setattr(on_linux, "_run_short_cmd", lambda argv, **_: said[argv[0]])
    monkeypatch.setenv("XDG_SESSION_ID", "2")
    assert on_linux.idle_seconds() is None and on_linux.uses_24_hour_clock() is False
    said["loginctl"] = "IdleHint=no\nIdleSinceHint=0"
    assert on_linux.idle_seconds() is None
    monkeypatch.setattr(on_linux.time, "time", lambda: 1_000.0)
    said["loginctl"] = "IdleHint=yes\nIdleSinceHint=400000000"
    assert on_linux.idle_seconds() == 600
    said["gdbus"] = "(uint64 12500,)"
    assert on_linux.idle_seconds() == 12.5

    for form, is_24 in (("%r", False), ("%I:%M:%S %p", False), ("%T", True), ("%H:%M:%S", True)):
        said["locale"] = form
        assert on_linux.uses_24_hour_clock() is is_24, form
    said["gsettings"] = "'12h'"
    assert on_linux.uses_24_hour_clock() is False


def test_stays_awake_until_told_otherwise(monkeypatch: pytest.MonkeyPatch) -> None:
    waits, real, asked = "import sys; sys.stdin.read()", subprocess.Popen, []

    def stand_in(argv: list[str], **more: Any) -> subprocess.Popen[bytes]:
        asked.append(argv)
        return real([sys.executable, "-c", waits], **more)

    monkeypatch.setattr(on_linux.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(on_linux.subprocess, "Popen", stand_in)
    guard = on_linux.KeepAwakeGuard("Night shift")
    assert guard.set_enabled(True) and guard.set_enabled(True) and guard.active
    assert len(asked) == 1 and asked[0][0] == "/usr/bin/systemd-inhibit" and asked[0][-1] == "/usr/bin/cat"
    holds = guard._holds
    assert holds is not None and holds.poll() is None
    assert guard.set_enabled(False) and not guard.active and holds.poll() == 0


@pytest.mark.skipif(sys.platform == "win32", reason="Windows needs an administrator for the links in /proc")
def test_memory_of_the_engines_of_lm_studio(tmp_path: Path) -> None:
    def program(pid: int, exe: str, held: int, moved: int) -> None:
        files(tmp_path / str(pid), status=f"Name:\tx\nVmRSS:\t{held} kB\nVmSwap:\t{moved} kB")
        os.symlink(exe, tmp_path / str(pid) / "exe")

    program(10, "/home/zoe/.lmstudio/extensions/backends/llama/server", 4 * 1024**2, 1024**2)
    program(11, "/home/zoe/.lmstudio/bin/lms", 4 * 1024**2, 0)
    program(12, "/usr/bin/python3", 4 * 1024**2, 0)
    assert model_memory._measure_on_linux(tmp_path) == (5 * 1024**3, 1024**3)


@pytest.mark.skipif(sys.platform != "win32", reason="Asks Windows itself")
def test_windows_says_how_warm_it_is_and_how_it_writes_the_time() -> None:
    assert night_power.read_thermal_state() in ("nominal", "fair", "serious")
    plan_limits._mac_uses_24_hour.cache_clear()
    assert plan_limits._mac_uses_24_hour() in (True, False)
    model_memory._measure_on_windows()
