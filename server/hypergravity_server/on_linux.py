"""What Linux says about itself: its power, its heat, and whether somebody is there. The Mac and Windows have calls for that,
Linux has files and small programs. Nothing comes back for what a computer does not say."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from .config import _run_short_cmd

SYS, PROC = Path("/sys/class"), Path("/proc")


def _said(file: Path) -> str:
    try:
        return file.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def _number(file: Path) -> int | None:
    said = _said(file)
    return int(said) if re.fullmatch(r"-?\d+", said) else None


def power() -> tuple[str, int | None] | None:
    """Mains or battery, and how full the battery is. The batteries of a mouse or a pen don't count."""
    percent, mains, runs_down = None, [], False
    supplies = sorted((SYS / "power_supply").glob("*"))
    for supply in supplies:
        kind = _said(supply / "type").lower()
        if kind == "battery" and _said(supply / "scope").lower() != "device":
            if percent is None:
                percent = _number(supply / "capacity")
            runs_down = runs_down or _said(supply / "status").lower() == "discharging"
        elif kind in ("mains", "usb"):
            mains.append(_number(supply / "online") == 1)
    if any(mains):
        return "ac", percent
    if percent is not None:
        return "battery" if runs_down or mains else "ac", percent
    # Without a battery, a computer that runs has power. A machine that shows no hardware at all says nothing.
    return ("ac", None) if (SYS / "power_supply").is_dir() else None


def thermal_state() -> str | None:
    """Each part has its own limits, so its temperature is held against those."""
    state = None
    for zone in (SYS / "thermal").glob("thermal_zone*"):
        temperature = _number(zone / "temp")
        if temperature is None or temperature <= 0:
            continue
        limits: dict[str, int] = {}
        for file in zone.glob("trip_point_*_type"):
            limit = _number(file.with_name(file.name.replace("_type", "_temp")))
            if limit and limit > 0:
                kind = _said(file)
                limits[kind] = min(limit, limits.get(kind, limit))
        if "critical" in limits and temperature >= limits["critical"]:
            return "critical"
        if "hot" in limits and temperature >= limits["hot"]:
            state = "serious"
        else:
            state = state or "nominal"
    return state


def idle_seconds() -> float | None:
    """How long nobody has touched the keyboard or the mouse. GNOME says it, the others only say when that was long ago."""
    if shutil.which("gdbus"):
        said = _run_short_cmd([
            "gdbus", "call", "--session", "--dest", "org.gnome.Mutter.IdleMonitor", "--object-path",
            "/org/gnome/Mutter/IdleMonitor/Core", "--method", "org.gnome.Mutter.IdleMonitor.GetIdletime",
        ])  # fmt: skip
        if found := re.search(r"uint64 (\d+)", said or ""):
            return int(found[1]) / 1000
    session = os.environ.get("XDG_SESSION_ID")
    if session and shutil.which("loginctl"):
        said = _run_short_cmd(["loginctl", "show-session", session, "-p", "IdleHint", "-p", "IdleSinceHint"]) or ""
        since = re.search(r"IdleSinceHint=(\d+)", said)
        if "IdleHint=yes" in said and since and int(since[1]):
            return max(0.0, time.time() - int(since[1]) / 1_000_000)
    return None


def is_memory_short() -> bool | None:
    """Whether programs have to wait for memory. Swap that is in use says little, Linux fills it ahead of time."""
    found = re.search(r"^some avg10=[\d.]+ avg60=([\d.]+)", _said(PROC / "pressure" / "memory"), re.MULTILINE)
    return float(found[1]) >= 10 if found else None


def uses_24_hour_clock() -> bool:
    chosen = _run_short_cmd(["gsettings", "get", "org.gnome.desktop.interface", "clock-format"]) if shutil.which("gsettings") else None
    if chosen and "h" in chosen:
        return "24h" in chosen
    form = _run_short_cmd(["locale", "t_fmt"]) if shutil.which("locale") else None
    return bool(form) and not re.search(r"%[rIlp]", form or "")


class KeepAwakeGuard:
    """Holds the computer awake for as long as it is on. The program that does it ends with its input, so also with us."""

    def __init__(self, reason: str = "Night shift") -> None:
        self._reason = reason
        self._holds: subprocess.Popen[bytes] | None = None

    @property
    def active(self) -> bool:
        return self._holds is not None

    def set_enabled(self, enabled: bool) -> bool:
        if not enabled:
            self.close()
            return True
        if self._holds is not None and self._holds.poll() is None:
            return True
        self._holds = None
        inhibit, waits = shutil.which("systemd-inhibit"), shutil.which("cat")
        if not inhibit or not waits:
            return False
        try:
            self._holds = subprocess.Popen(
                [inhibit, "--what=idle:sleep", "--who=Hypergravity", f"--why={self._reason}", "--mode=block", waits],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
            )  # fmt: skip
        except OSError:
            return False
        return True

    def close(self) -> None:
        holds, self._holds = self._holds, None
        if holds is None:
            return
        if holds.stdin:
            holds.stdin.close()
        try:
            holds.wait(2)
        except subprocess.TimeoutExpired:
            holds.kill()
            holds.wait()

    def __enter__(self) -> KeepAwakeGuard:
        self.set_enabled(True)
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
