"""Tests for iOS simulator management and persisted Preview sign-in tracking."""

from __future__ import annotations

import asyncio
import json
import math
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from hypergravity_server import words
from hypergravity_server.db import Database
from hypergravity_server.preview import simulators
from hypergravity_server.preview.sign_in import (
    InvalidOriginError,
    InvalidSignInError,
    SignInStore,
    SignInUpdate,
    normalize_origin,
)
from hypergravity_server.preview.simulators import (
    MAX_SIMULATORS,
    SimulatorAccessibilityError,
    SimulatorConflictError,
    SimulatorError,
    SimulatorInfo,
    SimulatorInputError,
    SimulatorNotFoundError,
    SimulatorService,
    SimulatorTapRequest,
    find_simulator_window,
    map_normalized_point,
    parse_simctl_devices,
    parse_simulator_windows,
)

UDID_BOOTED = "11111111-1111-1111-1111-111111111111"
UDID_SHUT_1 = "22222222-2222-2222-2222-222222222222"
UDID_SHUT_2 = "33333333-3333-3333-3333-333333333333"
UDID_MISSING = "99999999-9999-9999-9999-999999999999"


def _simctl_payload(devices_by_runtime: dict[str, list[dict[str, Any]]]) -> str:
    return json.dumps({"devices": devices_by_runtime})


def _device(
    udid: str,
    name: str,
    state: str = "Shutdown",
    *,
    available: bool = True,
) -> dict[str, Any]:
    return {
        "udid": udid,
        "name": name,
        "state": state,
        "isAvailable": available,
    }


def _default_simctl_json() -> str:
    return _simctl_payload(
        {
            "com.apple.CoreSimulator.SimRuntime.iOS-18-2": [
                _device(UDID_SHUT_1, "iPhone 16 Pro", "Shutdown"),
                _device(UDID_BOOTED, "iPhone 16", "Booted"),
                _device("44444444-4444-4444-4444-444444444444", "iPhone Old", "Shutdown", available=False),
            ],
            "com.apple.CoreSimulator.SimRuntime.iOS-17-5": [
                _device(UDID_SHUT_2, "iPhone 15", "Shutdown"),
            ],
            "com.apple.CoreSimulator.SimRuntime.watchOS-11-0": [
                _device("55555555-5555-5555-5555-555555555555", "Apple Watch", "Booted"),
            ],
        }
    )


def test_parse_simctl_devices_filters_sorts_and_marks_owners() -> None:
    sims = parse_simctl_devices(_default_simctl_json(), in_use={UDID_BOOTED: "sess-a"})
    assert [(s.udid, s.runtime, s.state, s.in_use_by_session, s.is_free) for s in sims] == [
        (UDID_BOOTED, "iOS 18.2", "Booted", "sess-a", False),
        (UDID_SHUT_2, "iOS 17.5", "Shutdown", None, True),
        (UDID_SHUT_1, "iOS 18.2", "Shutdown", None, True),
    ]


def test_parse_simctl_devices_rejects_bad_payloads() -> None:
    with pytest.raises(SimulatorError):
        parse_simctl_devices("not-json")
    with pytest.raises(SimulatorError):
        parse_simctl_devices('{"devices": []}')


async def test_list_simulators_caps_at_200_keeping_booted_first() -> None:
    entries = [_device(f"00000000-0000-0000-0000-{i:012d}", f"iPhone {i:03d}") for i in range(240)]
    entries.append(_device(UDID_BOOTED, "Zeta Booted", "Booted"))
    payload = _simctl_payload({"com.apple.CoreSimulator.SimRuntime.iOS-18-2": entries})

    async def fake_run(argv: list[str], timeout: float) -> tuple[int, str, str]:
        return 0, payload, ""

    service = SimulatorService(run_cmd=fake_run)
    listed = await service.list_simulators()
    assert len(listed) == MAX_SIMULATORS
    assert listed[0].udid == UDID_BOOTED
    assert listed[0].state == "Booted"


async def test_list_simulators_surfaces_simctl_failure() -> None:
    async def fail_run(argv: list[str], timeout: float) -> tuple[int, str, str]:
        return 1, "", "simctl unavailable"

    service = SimulatorService(run_cmd=fail_run)
    with pytest.raises(SimulatorError) as exc_info:
        await service.list_simulators()
    assert exc_info.value.status_code == 503
    assert "simctl unavailable" in str(exc_info.value)


async def test_boot_reuses_free_booted_and_refuses_second_without_confirm() -> None:
    state: dict[str, str] = {UDID_BOOTED: "Booted", UDID_SHUT_1: "Shutdown", UDID_SHUT_2: "Shutdown"}
    calls: list[list[str]] = []

    async def fake_run(argv: list[str], timeout: float) -> tuple[int, str, str]:
        calls.append(argv)
        if argv[:3] == ["xcrun", "simctl", "list"]:
            raw = _simctl_payload(
                {
                    "com.apple.CoreSimulator.SimRuntime.iOS-18-2": [
                        _device(UDID_BOOTED, "iPhone 16", state[UDID_BOOTED]),
                        _device(UDID_SHUT_1, "iPhone 16 Pro", state[UDID_SHUT_1]),
                        _device(UDID_SHUT_2, "iPhone 15", state[UDID_SHUT_2]),
                    ]
                }
            )
            return 0, raw, ""
        if argv[:3] == ["xcrun", "simctl", "boot"]:
            state[argv[3]] = "Booted"
            return 0, "", ""
        raise AssertionError(f"unexpected command: {argv}")

    service = SimulatorService(run_cmd=fake_run)

    # Without a UDID, any free booted simulator is reused with no boot call.
    reused = await service.boot()
    assert reused.reused is True
    assert reused.simulator.udid == UDID_BOOTED
    assert not any(cmd[:3] == ["xcrun", "simctl", "boot"] for cmd in calls)

    # Requesting the already-booted free simulator also reuses it.
    reused_same = await service.boot(UDID_BOOTED)
    assert reused_same.reused is True
    assert reused_same.simulator.udid == UDID_BOOTED

    # Requesting a second simulator without confirm_second fails with 409.
    with pytest.raises(SimulatorConflictError) as conflict:
        await service.boot(UDID_SHUT_1)
    assert conflict.value.status_code == 409
    assert str(conflict.value) == words.simulator_already_booted("iPhone 16")
    assert conflict.value.existing is not None
    assert conflict.value.existing.udid == UDID_BOOTED
    assert not any(cmd[:3] == ["xcrun", "simctl", "boot"] for cmd in calls)

    # Explicit confirm_second boots the requested device.
    second = await service.boot(UDID_SHUT_1, confirm_second=True, session_id="s2")
    assert second.reused is False
    assert second.simulator.udid == UDID_SHUT_1
    assert second.simulator.state == "Booted"
    assert second.simulator.in_use_by_session == "s2"
    assert second.simulator.is_free is False
    assert ["xcrun", "simctl", "boot", UDID_SHUT_1] in calls


async def test_boot_handles_busy_missing_invalid_and_concurrent_requests() -> None:
    state: dict[str, str] = {UDID_BOOTED: "Shutdown", UDID_SHUT_1: "Shutdown"}
    boot_calls: list[str] = []

    async def fake_run(argv: list[str], timeout: float) -> tuple[int, str, str]:
        if argv[:3] == ["xcrun", "simctl", "list"]:
            return (
                0,
                _simctl_payload(
                    {
                        "com.apple.CoreSimulator.SimRuntime.iOS-18-2": [
                            _device(UDID_BOOTED, "iPhone 16", state[UDID_BOOTED]),
                            _device(UDID_SHUT_1, "iPhone 16 Pro", state[UDID_SHUT_1]),
                        ]
                    }
                ),
                "",
            )
        if argv[:3] == ["xcrun", "simctl", "boot"]:
            boot_calls.append(argv[3])
            await asyncio.sleep(0.01)
            state[argv[3]] = "Booted"
            return 0, "", ""
        raise AssertionError(f"unexpected command: {argv}")

    service = SimulatorService(run_cmd=fake_run)
    first, second = await asyncio.gather(service.boot(), service.boot())
    assert len(boot_calls) == 1
    assert {first.reused, second.reused} == {False, True}
    assert first.simulator.udid == second.simulator.udid

    # Claiming by another session prevents reuse by s2 and refuses stealing.
    service.claim(first.simulator.udid, "s1")
    with pytest.raises(SimulatorConflictError):
        await service.boot(first.simulator.udid, session_id="s2")
    same_owner = await service.boot(first.simulator.udid, session_id="s1")
    assert same_owner.reused is True
    with pytest.raises(SimulatorConflictError):
        service.claim(first.simulator.udid, "s2")
    service.release_session("s1")

    with pytest.raises(SimulatorNotFoundError):
        await service.boot(UDID_MISSING)
    with pytest.raises(SimulatorInputError):
        await service.boot("--erase")

    async def empty_run(argv: list[str], timeout: float) -> tuple[int, str, str]:
        return 0, _simctl_payload({}), ""

    with pytest.raises(SimulatorNotFoundError) as empty_exc:
        await SimulatorService(run_cmd=empty_run).boot()
    assert str(empty_exc.value) == words.NO_SIMULATOR


async def test_boot_uses_external_in_use_callback() -> None:
    calls: list[list[str]] = []

    async def fake_run(argv: list[str], timeout: float) -> tuple[int, str, str]:
        calls.append(argv)
        if argv[:3] == ["xcrun", "simctl", "list"]:
            return 0, _default_simctl_json(), ""
        if argv[:3] == ["xcrun", "simctl", "boot"]:
            return 0, "", ""
        raise AssertionError(f"unexpected command: {argv}")

    # UDID_BOOTED is occupied by another session, so boot() starts a shutdown device instead.
    service = SimulatorService(run_cmd=fake_run, in_use_by=lambda: {UDID_BOOTED: "sess-a"})
    result = await service.boot()
    assert result.reused is False
    assert result.simulator.udid == UDID_SHUT_2
    assert ["xcrun", "simctl", "boot", UDID_SHUT_2] in calls


async def test_boot_without_udid_reuses_session_device_and_respects_booting() -> None:
    state: dict[str, str] = {UDID_BOOTED: "Shutdown", UDID_SHUT_1: "Shutdown"}
    boot_calls: list[str] = []

    async def fake_run(argv: list[str], timeout: float) -> tuple[int, str, str]:
        if argv[:3] == ["xcrun", "simctl", "list"]:
            return (
                0,
                _simctl_payload(
                    {
                        "com.apple.CoreSimulator.SimRuntime.iOS-18-2": [
                            _device(UDID_BOOTED, "iPhone 16", state[UDID_BOOTED]),
                            _device(UDID_SHUT_1, "iPhone 16 Pro", state[UDID_SHUT_1]),
                        ]
                    }
                ),
                "",
            )
        if argv[:3] == ["xcrun", "simctl", "boot"]:
            boot_calls.append(argv[3])
            state[argv[3]] = "Booted"
            return 0, "", ""
        raise AssertionError(f"unexpected command: {argv}")

    service = SimulatorService(run_cmd=fake_run)
    first = await service.boot(session_id="s1")
    second = await service.boot(session_id="s1")
    assert first.reused is False
    assert second.reused is True
    assert second.simulator.udid == first.simulator.udid
    assert second.simulator.in_use_by_session == "s1"
    assert boot_calls == [first.simulator.udid]

    # A free Booting simulator blocks starting another device.
    booting_calls: list[str] = []

    async def booting_run(argv: list[str], timeout: float) -> tuple[int, str, str]:
        if argv[:3] == ["xcrun", "simctl", "list"]:
            return (
                0,
                _simctl_payload(
                    {
                        "com.apple.CoreSimulator.SimRuntime.iOS-18-2": [
                            _device(UDID_BOOTED, "iPhone 16", "Booting"),
                            _device(UDID_SHUT_1, "iPhone 16 Pro", "Shutdown"),
                        ]
                    }
                ),
                "",
            )
        if argv[:3] == ["xcrun", "simctl", "boot"]:
            booting_calls.append(argv[3])
            return 0, "", ""
        raise AssertionError(f"unexpected command: {argv}")

    booting_service = SimulatorService(run_cmd=booting_run)
    with pytest.raises(SimulatorConflictError):
        await booting_service.boot()
    with pytest.raises(SimulatorConflictError):
        await booting_service.boot(UDID_SHUT_1)
    assert booting_calls == []

    owned_booting = SimulatorService(run_cmd=booting_run, in_use_by=lambda: {UDID_BOOTED: "s1"})
    with pytest.raises(SimulatorConflictError):
        await owned_booting.boot(session_id="s1")
    assert booting_calls == []


def test_map_normalized_point_and_window_matching() -> None:
    assert map_normalized_point(0.0, 0.0, (100.0, 236.0, 390.0, 844.0)) == (100.0, 236.0)
    assert map_normalized_point(0.5, 0.25, (100.0, 50.0, 400.0, 800.0)) == (300.0, 250.0)
    assert map_normalized_point(1.0, 1.0, (100.0, 50.0, 400.0, 800.0)) == (500.0, 850.0)

    for bad_x, bad_y in ((-0.1, 0.5), (0.5, 1.1), (math.nan, 0.5), (math.inf, 0.5), (True, 0.5)):
        with pytest.raises(SimulatorInputError):
            map_normalized_point(bad_x, bad_y, (0.0, 0.0, 100.0, 100.0))  # type: ignore[arg-type]

    with pytest.raises(SimulatorError):
        map_normalized_point(0.5, 0.5, (0.0, 0.0, 0.0, 100.0))

    raw_windows = (
        f"0\x1f0\x1f400\x1f836\x1f0\x1f36\x1f400\x1f800\x1fiPhone 16 Pro \u2013 iOS 18.2\x1e"
        f"500\x1f20\x1f390\x1f880\x1f500\x1f56\x1f390\x1f844\x1fiPhone 16 \u2013 iOS 18.2\x1e"
    )
    windows = parse_simulator_windows(raw_windows)
    iphone16 = SimulatorInfo(udid=UDID_BOOTED, name="iPhone 16", runtime="iOS 18.2", state="Booted")
    assert find_simulator_window(windows, iphone16) == (500.0, 56.0, 390.0, 844.0)

    # Prefix matching keeps runtime strict so another runtime or version prefix never matches.
    other_runtime = parse_simulator_windows(
        f"0\x1f0\x1f390\x1f880\x1f0\x1f36\x1f390\x1f844\x1fiPhone 16 \u2013 iOS 17.5\x1e"
    )
    with pytest.raises(SimulatorError) as wrong_rt:
        find_simulator_window(other_runtime, iphone16)
    assert wrong_rt.value.status_code == 409

    longer_runtime = parse_simulator_windows(
        f"0\x1f0\x1f390\x1f880\x1f0\x1f36\x1f390\x1f844\x1fiPhone 16 \u2013 iOS 18.20\x1e"
    )
    with pytest.raises(SimulatorError):
        find_simulator_window(longer_runtime, iphone16)

    with_build = parse_simulator_windows(
        f"0\x1f0\x1f390\x1f880\x1f0\x1f36\x1f390\x1f844\x1fiPhone 16 \u2013 iOS 18.2 (22C150)\x1e"
    )
    assert find_simulator_window(with_build, iphone16) == (0.0, 36.0, 390.0, 844.0)

    paren_build = parse_simulator_windows(
        f"0\x1f0\x1f390\x1f880\x1f0\x1f36\x1f390\x1f844\x1fiPhone 16 (iOS 18.2 22C150)\x1e"
    )
    assert find_simulator_window(paren_build, iphone16) == (0.0, 36.0, 390.0, 844.0)

    missing_content = parse_simulator_windows(
        f"0\x1f0\x1f390\x1f880\x1f\x1f\x1f\x1f\x1fiPhone 16 \u2013 iOS 18.2\x1e"
    )
    with pytest.raises(SimulatorError):
        find_simulator_window(missing_content, iphone16)

    outside_content = parse_simulator_windows(
        f"100\x1f100\x1f390\x1f880\x1f50\x1f136\x1f390\x1f844\x1fiPhone 16 \u2013 iOS 18.2\x1e"
    )
    with pytest.raises(SimulatorError):
        find_simulator_window(outside_content, iphone16)

    missing = SimulatorInfo(udid=UDID_SHUT_2, name="iPhone 15", runtime="iOS 17.5", state="Booted")
    with pytest.raises(SimulatorError) as not_found:
        find_simulator_window(windows, missing)
    assert not_found.value.status_code == 409

    ambiguous = parse_simulator_windows(
        "0\x1f0\x1f390\x1f880\x1f0\x1f36\x1f390\x1f844\x1fiPhone 16 - iOS 18.2 (A)\x1e"
        "10\x1f0\x1f390\x1f880\x1f10\x1f36\x1f390\x1f844\x1fiPhone 16 - iOS 18.2 (B)\x1e"
    )
    with pytest.raises(SimulatorError):
        find_simulator_window(ambiguous, iphone16)


async def test_tap_and_type_dispatch_and_accessibility_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dispatched: list[tuple[str, float | None, float | None, str | None]] = []

    async def fake_run(argv: list[str], timeout: float) -> tuple[int, str, str]:
        return 0, _default_simctl_json(), ""

    async def fake_dispatch(
        sim: SimulatorInfo, x: float | None, y: float | None, text: str | None
    ) -> None:
        dispatched.append((sim.udid, x, y, text))

    # Denied Accessibility raises 403 and never dispatches.
    denied = SimulatorService(
        run_cmd=fake_run,
        accessibility_check=lambda: False,
        dispatch=fake_dispatch,
    )
    with pytest.raises(SimulatorAccessibilityError) as acc_err:
        await denied.tap(UDID_BOOTED, 0.5, 0.5, text="hello")
    assert acc_err.value.status_code == 403
    assert str(acc_err.value) == words.SIMULATOR_ACCESSIBILITY_MISSING
    assert dispatched == []

    with pytest.raises(SimulatorAccessibilityError):
        await denied.type_text(UDID_BOOTED, "hello")
    assert dispatched == []

    # Allowed Accessibility dispatches tap/type and enforces validation.
    allowed = SimulatorService(
        run_cmd=fake_run,
        accessibility_check=lambda: True,
        dispatch=fake_dispatch,
    )
    await allowed.tap(UDID_BOOTED, 0.25, 0.75, text="hi")
    await allowed.type_text(UDID_BOOTED, "world")
    assert dispatched == [
        (UDID_BOOTED, 0.25, 0.75, "hi"),
        (UDID_BOOTED, None, None, "world"),
    ]

    with pytest.raises(SimulatorConflictError):
        await allowed.tap(UDID_SHUT_1, 0.5, 0.5)
    with pytest.raises(SimulatorNotFoundError):
        await allowed.tap(UDID_MISSING, 0.5, 0.5)
    with pytest.raises(SimulatorInputError):
        await allowed.tap(UDID_BOOTED, 1.5, 0.5)
    with pytest.raises(SimulatorInputError):
        await allowed.tap(UDID_BOOTED, 0.5, 0.5, text="bad\x00text")
    with pytest.raises(SimulatorInputError):
        await allowed.type_text(UDID_BOOTED, "")

    # Default Mac path focuses the window, checks occlusion, maps to content bounds, and maps errors to 403/409.
    events: list[tuple[str, Any]] = []
    window_record = "100\x1f200\x1f400\x1f836\x1f100\x1f236\x1f400\x1f800\x1fiPhone 16 \u2013 iOS 18.2\x1e"
    unoccluded_calls: list[tuple[float, float, tuple[float, float, float, float]]] = []
    unoccluded_result = True

    def fake_unoccluded(px: float, py: float, outer: tuple[float, float, float, float]) -> bool:
        unoccluded_calls.append((px, py, outer))
        events.append(("unoccluded", (px, py)))
        return unoccluded_result

    monkeypatch.setattr(simulators, "_is_point_unoccluded", fake_unoccluded)
    monkeypatch.setattr(simulators, "_post_mac_click", lambda px, py: events.append(("click", (px, py))))
    monkeypatch.setattr(simulators, "_post_mac_text", lambda text: events.append(("text", text)))

    async def osascript_denied(argv: list[str], timeout: float) -> tuple[int, str, str]:
        if argv[0] == "xcrun":
            return 0, _default_simctl_json(), ""
        return 1, "", "execution error: osascript is not allowed assistive access. (-25211)"

    default_denied = SimulatorService(run_cmd=osascript_denied, accessibility_check=lambda: True)
    with pytest.raises(SimulatorAccessibilityError) as osa_err:
        await default_denied.tap(UDID_BOOTED, 0.5, 0.5, text="abc")
    assert osa_err.value.status_code == 403
    assert events == []

    async def osascript_focus_failed(argv: list[str], timeout: float) -> tuple[int, str, str]:
        if argv[0] == "xcrun":
            return 0, _default_simctl_json(), ""
        if argv[-1] == "iPhone 16 \u2013 iOS 18.2":
            events.append(("focus_failed", argv[-1]))
            return 1, "", "Simulator window could not be focused (1702)"
        return 0, window_record, ""

    focus_fail_svc = SimulatorService(run_cmd=osascript_focus_failed, accessibility_check=lambda: True)
    with pytest.raises(SimulatorError) as focus_err:
        await focus_fail_svc.type_text(UDID_BOOTED, "hello\n")
    assert focus_err.value.status_code == 409
    assert events == [("focus_failed", "iPhone 16 \u2013 iOS 18.2")]

    events.clear()
    with pytest.raises(SimulatorError):
        await focus_fail_svc.tap(UDID_BOOTED, 0.5, 0.25, text="hello")
    assert events == [("focus_failed", "iPhone 16 \u2013 iOS 18.2")]

    async def osascript_ok(argv: list[str], timeout: float) -> tuple[int, str, str]:
        if argv[0] == "xcrun":
            return 0, _default_simctl_json(), ""
        if len(argv) >= 5 and argv[3] == "--":
            events.append(("focus", argv[4]))
            return 0, "ok", ""
        return 0, window_record, ""

    events.clear()
    unoccluded_result = False
    default_ok = SimulatorService(run_cmd=osascript_ok, accessibility_check=lambda: True)
    with pytest.raises(SimulatorError) as occ_err:
        await default_ok.tap(UDID_BOOTED, 0.5, 0.02, text="ok")
    assert occ_err.value.status_code == 409
    assert events == [
        ("focus", "iPhone 16 \u2013 iOS 18.2"),
        ("unoccluded", (300.0, 252.0)),
    ]

    events.clear()
    unoccluded_calls.clear()
    unoccluded_result = True
    await default_ok.tap(UDID_BOOTED, 0.5, 0.02, text="ok")
    assert unoccluded_calls == [(300.0, 252.0, (100.0, 200.0, 400.0, 836.0))]
    assert events == [
        ("focus", "iPhone 16 \u2013 iOS 18.2"),
        ("unoccluded", (300.0, 252.0)),
        ("click", (300.0, 252.0)),
        ("text", "ok"),
    ]

    events.clear()
    await default_ok.type_text(UDID_BOOTED, "hello")
    assert events == [
        ("focus", "iPhone 16 \u2013 iOS 18.2"),
        ("text", "hello"),
    ]

    # Missing content bounds fails with 409 instead of clicking the title bar.
    async def osascript_no_content(argv: list[str], timeout: float) -> tuple[int, str, str]:
        if argv[0] == "xcrun":
            return 0, _default_simctl_json(), ""
        return 0, "100\x1f200\x1f400\x1f836\x1f\x1f\x1f\x1f\x1fiPhone 16 \u2013 iOS 18.2\x1e", ""

    events.clear()
    no_content_svc = SimulatorService(run_cmd=osascript_no_content, accessibility_check=lambda: True)
    with pytest.raises(SimulatorError) as nc_err:
        await no_content_svc.tap(UDID_BOOTED, 0.5, 0.02)
    assert nc_err.value.status_code == 409
    assert events == []

    with pytest.raises(ValidationError):
        SimulatorTapRequest(x=True, y=0.5)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        SimulatorTapRequest(x=0.5, y=1.2)


async def test_concurrent_tap_and_type_calls_do_not_interleave() -> None:
    order: list[str] = []

    async def fake_run(argv: list[str], timeout: float) -> tuple[int, str, str]:
        return 0, _default_simctl_json(), ""

    async def slow_dispatch(
        sim: SimulatorInfo, x: float | None, y: float | None, text: str | None
    ) -> None:
        label = text or "tap"
        order.append(f"start:{label}")
        await asyncio.sleep(0.01)
        order.append(f"end:{label}")

    service = SimulatorService(
        run_cmd=fake_run,
        accessibility_check=lambda: True,
        dispatch=slow_dispatch,
    )
    await asyncio.gather(
        service.tap(UDID_BOOTED, 0.2, 0.2, text="alice"),
        service.tap(UDID_BOOTED, 0.8, 0.8, text="bob"),
        service.type_text(UDID_BOOTED, "carol"),
    )
    assert order == [
        "start:alice",
        "end:alice",
        "start:bob",
        "end:bob",
        "start:carol",
        "end:carol",
    ]


def test_normalize_origin_allows_exact_and_rejects_unsafe_inputs() -> None:
    assert normalize_origin("https://Docs.Stripe.COM:443/") == "https://docs.stripe.com"
    assert normalize_origin("https://app.example.com:8443") == "https://app.example.com:8443"
    assert normalize_origin("https://[2001:db8::1]:8443") == "https://[2001:db8::1]:8443"
    assert normalize_origin("http://127.0.0.1:5173", project_ports={5173}) == "http://127.0.0.1:5173"
    assert normalize_origin("http://LOCALHOST:5173/", project_ports=[5173]) == "http://localhost:5173"
    assert normalize_origin("http://[0:0::1]:5173", project_ports={5173}) == "http://[::1]:5173"
    assert normalize_origin("http://127.0.0.1:80", project_ports={80}) == "http://127.0.0.1"
    assert normalize_origin("https://docs.stripe.com", project_ports=set()) == "https://docs.stripe.com"

    rejected = [
        "*",
        "https://*.example.com",
        "https://example.com:*",
        "https://sub.*.example.com",
        "http://example.com",
        "http://0.0.0.0:5173",
        "http://192.168.1.5:5173",
        "http://127.0.0.1.nip.io:5173",
        "http://2130706433:5173",
        "https://example.com/login",
        "https://example.com//",
        "https://example.com?next=/",
        "https://example.com#top",
        "https://user:pass@example.com",
        "https://user@example.com",
        "https://example.com:",
        "https://example.com:0",
        "https://example.com:0443",
        "https://example.com:65536",
        "https://example.com:abc",
        "https://[2001:db8::1%25en0]",
        "https://example..com",
        "https://-bad.example.com",
        "https://example.com.",
        "https://ex ample.com",
        "https://example.com\\@evil.com",
        "file:///Users/me/Cookies",
        "javascript:alert(1)",
        "wss://example.com",
        "chrome://settings",
        "https://b\u00fccher.example",
    ]
    for bad in rejected:
        with pytest.raises(InvalidOriginError) as exc_info:
            normalize_origin(bad, project_ports={5173})
        if len(bad) > 6:
            assert bad not in str(exc_info.value)

    # Non-project loopback ports (helper, LM Studio, other servers) are refused for both http and https.
    for scheme in ("http", "https"):
        for host in ("127.0.0.1", "localhost", "[::1]"):
            for port in (8765, 1234, 5174):
                with pytest.raises(InvalidOriginError):
                    normalize_origin(f"{scheme}://{host}:{port}", project_ports={5173})
        with pytest.raises(InvalidOriginError):
            normalize_origin(f"{scheme}://127.0.0.1:5173", project_ports=set())
    assert normalize_origin("https://127.0.0.1:5173", project_ports={5173}) == "https://127.0.0.1:5173"
    assert normalize_origin("https://127.0.0.1:8443") == "https://127.0.0.1:8443"
    with pytest.raises(InvalidOriginError):
        normalize_origin("http://127.0.0.1:5173", project_ports=[True])  # type: ignore[list-item]


def test_sign_in_update_forbids_browser_cookie_fields_and_non_bool_active() -> None:
    ok = SignInUpdate(
        project="/tmp/app",
        session_id="s1",
        origin="https://app.example.com",
        active=True,
    )
    assert ok.active is True

    with pytest.raises(ValidationError):
        SignInUpdate(project="/tmp/app", session_id="s1", origin="https://app.example.com", active=True, browser="safari")  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        SignInUpdate(project="/tmp/app", session_id="s1", origin="https://app.example.com", active=True, cookies="sid=secret")  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        SignInUpdate(project="/tmp/app", session_id="s1", origin="https://app.example.com", active="true")  # type: ignore[arg-type]


async def test_sign_in_store_lazy_persistence_and_restart_reload(tmp_path: Path) -> None:
    db_path = tmp_path / "home" / "hypergravity.db"
    proj_a = tmp_path / "harbor"
    proj_b = tmp_path / "notes"
    proj_a.mkdir()
    proj_b.mkdir()
    symlink_a = tmp_path / "harbor-link"
    symlink_a.symlink_to(proj_a)

    db1 = Database(db_path)
    await db1.init()
    store1 = SignInStore(db1)

    # Table is created lazily, never during __init__.
    with sqlite3.connect(db_path) as conn:
        assert (
            conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'preview_sign_ins'"
            ).fetchone()
            is None
        )

    assert await store1.origins(str(proj_a)) == []
    with sqlite3.connect(db_path) as conn:
        cols = [row[1] for row in conn.execute("PRAGMA table_info(preview_sign_ins)").fetchall()]
    assert cols == ["project", "origin", "updated_at"]

    # Persist origins for two projects and verify symlink resolves to the same project.
    saved = await store1.set_active(str(proj_a), "https://App.Example.COM:443/", True)
    assert saved == ["https://app.example.com"]
    saved = await store1.update(
        SignInUpdate(
            project=str(symlink_a),
            session_id="s1",
            origin="http://127.0.0.1:5173",
            active=True,
        ),
        project_ports={5173},
    )
    assert saved == ["http://127.0.0.1:5173", "https://app.example.com"]
    await store1.set_active(str(proj_b), "https://docs.stripe.com", True)

    with pytest.raises(InvalidSignInError):
        await store1.set_active("relative/path", "https://app.example.com", True)
    with pytest.raises(InvalidOriginError):
        await store1.set_active(str(proj_a), "http://127.0.0.1:8765", True, project_ports={5173})

    # Simulate a full helper restart with a fresh Database and SignInStore.
    store2 = SignInStore(Database(db_path))
    assert store2.is_loaded is False
    assert store2.has_cached_active(str(proj_a)) is True
    with pytest.raises(RuntimeError):
        store2.cached_origins(str(proj_a))
    assert await store2.origins(str(proj_a)) == [
        "http://127.0.0.1:5173",
        "https://app.example.com",
    ]
    assert store2.is_loaded is True
    assert store2.has_cached_active(str(proj_a)) is True
    assert store2.has_cached_active(str(tmp_path / "never-signed-in")) is False
    assert store2.cached_origins(str(proj_a)) == [
        "http://127.0.0.1:5173",
        "https://app.example.com",
    ]
    assert await store2.has_active(str(symlink_a)) is True
    assert await store2.is_active(str(proj_a), "https://app.example.com") is True
    assert await store2.is_active(str(proj_a), "https://docs.stripe.com") is False
    assert await store2.origins(str(proj_b)) == ["https://docs.stripe.com"]
    assert await store2.all_origins() == {
        str(proj_a.resolve()): ["http://127.0.0.1:5173", "https://app.example.com"],
        str(proj_b.resolve()): ["https://docs.stripe.com"],
    }

    # Clearing a stored loopback origin works even when project_ports no longer includes it.
    remaining = await store2.set_active(
        str(proj_a),
        "http://127.0.0.1:5173",
        False,
        project_ports=set(),
    )
    assert remaining == ["https://app.example.com"]

    store3 = SignInStore(Database(db_path))
    assert await store3.origins(str(proj_a)) == ["https://app.example.com"]
    assert await store3.origins(str(proj_b)) == ["https://docs.stripe.com"]


async def test_sign_in_store_keeps_active_guard_when_db_write_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = Database(tmp_path / "home" / "hypergravity.db")
    project = tmp_path / "harbor"
    project.mkdir()
    store = SignInStore(db)
    await store.set_active(str(project), "https://app.example.com", True)

    async def fail_write(fn: Any) -> Any:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(db, "_run_write", fail_write)
    with pytest.raises(sqlite3.OperationalError):
        await store.set_active(str(project), "https://app.example.com", False)

    assert await store.is_active(str(project), "https://app.example.com") is True
    assert store.has_cached_active(str(project)) is True


async def test_sign_in_store_applies_committed_change_on_cancel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = Database(tmp_path / "home" / "hypergravity.db")
    project = tmp_path / "harbor"
    project.mkdir()
    store = SignInStore(db)
    await store.load()

    real_run_write = db._run_write

    async def commit_then_cancel(fn: Any) -> Any:
        await real_run_write(fn)
        raise asyncio.CancelledError

    monkeypatch.setattr(db, "_run_write", commit_then_cancel)

    with pytest.raises(asyncio.CancelledError):
        await store.set_active(str(project), "https://app.example.com", True)
    assert await store.is_active(str(project), "https://app.example.com") is True
    assert store.has_cached_active(str(project)) is True

    with pytest.raises(asyncio.CancelledError):
        await store.set_active(str(project), "https://app.example.com", False)
    assert await store.is_active(str(project), "https://app.example.com") is False
    assert store.has_cached_active(str(project)) is False
