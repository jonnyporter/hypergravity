"""iOS simulator listing, reuse-first booting, and Mac tap/type dispatch."""

from __future__ import annotations

import asyncio
import ctypes
import json
import math
import re
import signal
import sys
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, Field, StrictBool, field_validator

from ..system import host as native
from .. import words
from ..hyg.words import span

MAX_SIMULATORS = 200
MAX_TYPE_CHARS = 4000

_SIMCTL_TIMEOUT = 15.0
_BOOT_TIMEOUT = 60.0
_OSASCRIPT_TIMEOUT = 10.0

_RUNTIME_PREFIX = "com.apple.CoreSimulator.SimRuntime."
_UDID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,63}$")

_CG_EVENT_LEFT_MOUSE_DOWN = 1
_CG_EVENT_LEFT_MOUSE_UP = 2
_CG_MOUSE_BUTTON_LEFT = 0
_CG_HID_EVENT_TAP = 0
_CG_WINDOW_LIST_OPTION_ON_SCREEN_ONLY = 1 << 0
_CG_WINDOW_LIST_EXCLUDE_DESKTOP_ELEMENTS = 1 << 4
_CG_NULL_WINDOW_ID = 0
_CF_STRING_ENCODING_UTF8 = 0x08000100
_CF_NUMBER_SINT64_TYPE = 4
_CF_NUMBER_FLOAT64_TYPE = 6
_KEY_RETURN = 0x24
_KEY_TAB = 0x30

_RECORD_SEP = "\x1e"
_UNIT_SEP = "\x1f"

_LIST_WINDOWS_SCRIPT = """
tell application "System Events"
    if not (exists process "Simulator") then
        error "Simulator not running" number 1700
    end if
    tell process "Simulator"
        set out to ""
        set rs to ASCII character 30
        set us to ASCII character 31
        repeat with w in windows
            set {wx, wy} to position of w
            set {ww, wh} to size of w
            set wn to name of w
            set cx to ""
            set cy to ""
            set cw to ""
            set ch to ""
            try
                set bestArea to 0
                repeat with g in groups of w
                    set {gx, gy} to position of g
                    set {gw, gh} to size of g
                    set gArea to gw * gh
                    if gw > 0 and gh > 0 and gArea > bestArea then
                        set bestArea to gArea
                        set cx to gx
                        set cy to gy
                        set cw to gw
                        set ch to gh
                        try
                            set innerBest to 0
                            repeat with ig in groups of g
                                set {ix, iy} to position of ig
                                set {iw, ih} to size of ig
                                set iArea to iw * ih
                                if iw > 0 and ih > 0 and ih > (wh * 0.4) and iArea > innerBest then
                                    set innerBest to iArea
                                    set cx to ix
                                    set cy to iy
                                    set cw to iw
                                    set ch to ih
                                end if
                            end repeat
                        end try
                    end if
                end repeat
            end try
            set out to out & (wx as text) & us & (wy as text) & us & (ww as text) & us & (wh as text) & us & (cx as text) & us & (cy as text) & us & (cw as text) & us & (ch as text) & us & wn & rs
        end repeat
        return out
    end tell
end tell
"""

_FOCUS_WINDOW_SCRIPT = """
on run argv
    set targetTitle to item 1 of argv
    tell application "System Events"
        if not (exists process "Simulator") then
            error "Simulator not running" number 1700
        end if
        tell process "Simulator"
            set matchWin to missing value
            repeat with w in windows
                if name of w is targetTitle then
                    set matchWin to w
                    exit repeat
                end if
            end repeat
            if matchWin is missing value then
                error "Simulator window not found" number 1701
            end if
            set frontmost to true
            perform action "AXRaise" of matchWin
            repeat 10 times
                if frontmost and (exists window 1) and (name of window 1 is targetTitle) then
                    return "ok"
                end if
                delay 0.05
            end repeat
            error "Simulator window could not be focused" number 1702
        end tell
    end tell
end run
"""

Bounds = tuple[float, float, float, float]


@dataclass(frozen=True)
class SimulatorWindow:
    outer_bounds: Bounds
    content_bounds: Bounds | None
    title: str

RunCmd = Callable[[list[str], float], Awaitable[tuple[int, str, str]]]
DispatchInput = Callable[["SimulatorInfo", float | None, float | None, str | None], Awaitable[None]]


class SimulatorError(RuntimeError):
    """A simulator action failed with an HTTP status code for API callers."""

    status_code: int = 500

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        if status_code is not None:
            self.status_code = status_code


class SimulatorInputError(SimulatorError):
    status_code = 400


class SimulatorAccessibilityError(SimulatorError):
    status_code = 403


class SimulatorNotFoundError(SimulatorError):
    status_code = 404


class SimulatorConflictError(SimulatorError):
    status_code = 409

    def __init__(self, message: str, *, existing: SimulatorInfo | None = None) -> None:
        super().__init__(message, status_code=409)
        self.existing = existing


class SimulatorInfo(BaseModel):
    udid: str
    name: str
    runtime: str
    state: str
    in_use_by_session: str | None = None
    is_free: bool = True


class SimulatorBootRequest(BaseModel):
    udid: str | None = Field(default=None, max_length=64)
    confirm_second: StrictBool = False


class SimulatorBootResult(BaseModel):
    simulator: SimulatorInfo
    reused: bool


class SimulatorTapRequest(BaseModel):
    x: float
    y: float
    text: str | None = Field(default=None, max_length=MAX_TYPE_CHARS)

    @field_validator("x", "y", mode="before")
    @classmethod
    def _reject_bool_coord(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("Tap coordinates must be numbers between 0 and 1.")
        return value

    @field_validator("x", "y")
    @classmethod
    def _check_unit_coord(cls, value: float) -> float:
        if not math.isfinite(value) or not (0.0 <= value <= 1.0):
            raise ValueError("Tap coordinates must be between 0 and 1.")
        return float(value)

    @field_validator("text")
    @classmethod
    def _check_text(cls, value: str | None) -> str | None:
        return _validate_text(value)


class _CGPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class _CGSize(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


class _CGRect(ctypes.Structure):
    _fields_ = [("origin", _CGPoint), ("size", _CGSize)]


def _parse_runtime(raw: str) -> str | None:
    if raw.startswith(_RUNTIME_PREFIX):
        suffix = raw[len(_RUNTIME_PREFIX):]
        if suffix == "iOS":
            return "iOS"
        if suffix.startswith("iOS-"):
            return "iOS " + suffix[4:].replace("-", ".")
        return None
    if raw == "iOS" or raw.startswith("iOS "):
        return raw
    return None


def _validate_udid(udid: str) -> str:
    if not isinstance(udid, str):
        raise SimulatorInputError("Invalid simulator identifier.")
    cleaned = udid.strip()
    if not _UDID_RE.fullmatch(cleaned):
        raise SimulatorInputError("Invalid simulator identifier.")
    return cleaned


def _validate_point(x: float, y: float) -> tuple[float, float]:
    for coord in (x, y):
        if isinstance(coord, bool) or not isinstance(coord, (int, float)):
            raise SimulatorInputError("Tap coordinates must be between 0 and 1.")
        if not math.isfinite(coord) or not (0.0 <= float(coord) <= 1.0):
            raise SimulatorInputError("Tap coordinates must be between 0 and 1.")
    return (float(x), float(y))


def _validate_text(text: str | None) -> str | None:
    if text is None:
        return None
    if not isinstance(text, str):
        raise SimulatorInputError("Text must be a string.")
    if "\x00" in text:
        raise SimulatorInputError("Text can’t contain null bytes.")
    if len(text) > MAX_TYPE_CHARS:
        raise SimulatorInputError(f"Text can’t exceed {MAX_TYPE_CHARS} characters.")
    return text


def parse_simctl_devices(
    raw_json: str, in_use: Mapping[str, str] | None = None
) -> list[SimulatorInfo]:
    """Parse `simctl list devices --json` into sorted iOS simulator entries."""
    try:
        payload = json.loads(raw_json)
    except ValueError as exc:
        raise SimulatorError("Couldn’t read the simulator list.") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("devices"), dict):
        raise SimulatorError("Couldn’t read the simulator list.")
    owners = in_use or {}
    sims: list[SimulatorInfo] = []
    for raw_runtime, entries in payload["devices"].items():
        runtime = _parse_runtime(str(raw_runtime))
        if runtime is None or not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict) or entry.get("isAvailable") is False:
                continue
            udid = entry.get("udid")
            name = entry.get("name")
            if not isinstance(udid, str) or not isinstance(name, str):
                continue
            udid = udid.strip()
            name = name.strip()
            if not name or not _UDID_RE.fullmatch(udid):
                continue
            raw_state = entry.get("state")
            state = raw_state.strip() if isinstance(raw_state, str) and raw_state.strip() else "Unknown"
            owner = owners.get(udid)
            sims.append(
                SimulatorInfo(
                    udid=udid,
                    name=name,
                    runtime=runtime,
                    state=state,
                    in_use_by_session=owner,
                    is_free=owner is None,
                )
            )
    # Keep booted and free simulators ahead of shutdown ones before applying the 200-item cap.
    sims.sort(
        key=lambda sim: (
            0 if sim.state == "Booted" else 1,
            0 if sim.is_free else 1,
            sim.name.lower(),
            sim.runtime.lower(),
            sim.udid,
        )
    )
    return sims


def map_normalized_point(
    x: float, y: float, bounds: tuple[float, float, float, float]
) -> tuple[float, float]:
    """Map normalized (0..1) tap coordinates onto screen points inside `bounds`."""
    nx, ny = _validate_point(x, y)
    wx, wy, ww, wh = bounds
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in bounds):
        raise SimulatorError(words.SIMULATOR_NOT_RESPONDING, status_code=409)
    if ww <= 0 or wh <= 0:
        raise SimulatorError(words.SIMULATOR_NOT_RESPONDING, status_code=409)
    return (float(wx) + nx * float(ww), float(wy) + ny * float(wh))


def _parse_optional_bounds(parts: list[str]) -> Bounds | None:
    if any(not part.strip() for part in parts):
        return None
    try:
        values = tuple(float(part.strip()) for part in parts)
    except ValueError:
        return None
    if not all(math.isfinite(v) for v in values):
        return None
    return (values[0], values[1], values[2], values[3])


def _content_inside_outer(content: Bounds | None, outer: Bounds) -> Bounds | None:
    if content is None:
        return None
    cx, cy, cw, ch = content
    wx, wy, ww, wh = outer
    if cw <= 0 or ch <= 0 or ww <= 0 or wh <= 0:
        return None
    # Allow 1 pt rounding slack between the AX window and its display group frame.
    if cx < wx - 1.0 or cy < wy - 1.0 or cx + cw > wx + ww + 1.0 or cy + ch > wy + wh + 1.0:
        return None
    return content


def parse_simulator_windows(output: str) -> list[SimulatorWindow]:
    windows: list[SimulatorWindow] = []
    for record in output.split(_RECORD_SEP):
        if not record:
            continue
        parts = record.split(_UNIT_SEP, 8)
        if len(parts) != 9:
            continue
        outer = _parse_optional_bounds(parts[:4])
        if outer is None:
            continue
        content = _content_inside_outer(_parse_optional_bounds(parts[4:8]), outer)
        windows.append(
            SimulatorWindow(
                outer_bounds=outer,
                content_bounds=content,
                title=parts[8].strip(),
            )
        )
    return windows


def find_simulator_window_match(
    windows: list[SimulatorWindow],
    simulator: SimulatorInfo,
) -> SimulatorWindow:
    exact_titles = {
        simulator.name,
        f"{simulator.name} - {simulator.runtime}",
        f"{simulator.name} \u2013 {simulator.runtime}",
        f"{simulator.name} \u2014 {simulator.runtime}",
        f"{simulator.name} ({simulator.runtime})",
    }
    exact = [win for win in windows if win.title in exact_titles]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        raise SimulatorError(words.SIMULATOR_NOT_RESPONDING, status_code=409)
    # Require simulator.runtime in prefix matching so another runtime window is never picked.
    escaped_name = re.escape(simulator.name)
    escaped_runtime = re.escape(simulator.runtime)
    prefix_re = re.compile(
        rf"^{escaped_name}(?: [-\u2013\u2014] {escaped_runtime}(?:$|\s|\()| \({escaped_runtime}(?:\)|\s))"
    )
    prefixed = [win for win in windows if prefix_re.match(win.title)]
    if len(prefixed) == 1:
        return prefixed[0]
    raise SimulatorError(words.SIMULATOR_NOT_RESPONDING, status_code=409)


def find_simulator_window(
    windows: list[SimulatorWindow],
    simulator: SimulatorInfo,
) -> Bounds:
    matched = find_simulator_window_match(windows, simulator)
    if matched.content_bounds is None:
        raise SimulatorError(words.SIMULATOR_NOT_RESPONDING, status_code=409)
    return matched.content_bounds


def _is_accessibility_error(output: str) -> bool:
    low = output.lower()
    return (
        "not allowed assistive access" in low
        or "assistive access" in low
        or "-25211" in low
        or "-1719" in low
    )


def check_accessibility() -> bool:
    """Read-only Accessibility trust check without triggering a macOS prompt."""
    if sys.platform != "darwin":
        return False
    try:
        app_services = ctypes.CDLL(
            "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
        )
        fn = app_services.AXIsProcessTrusted
        fn.argtypes = []
        fn.restype = ctypes.c_bool
        return bool(fn())
    except (OSError, AttributeError):
        return False


def _load_event_libs() -> tuple[Any, Any]:
    cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    cg.CGEventCreateMouseEvent.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        _CGPoint,
        ctypes.c_uint32,
    ]
    cg.CGEventCreateMouseEvent.restype = ctypes.c_void_p
    cg.CGEventCreateKeyboardEvent.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint16,
        ctypes.c_bool,
    ]
    cg.CGEventCreateKeyboardEvent.restype = ctypes.c_void_p
    cg.CGEventKeyboardSetUnicodeString.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_uint16),
    ]
    cg.CGEventKeyboardSetUnicodeString.restype = None
    cg.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
    cg.CGEventPost.restype = None
    cg.CGWindowListCopyWindowInfo.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
    cg.CGWindowListCopyWindowInfo.restype = ctypes.c_void_p
    cg.CGRectMakeWithDictionaryRepresentation.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(_CGRect),
    ]
    cg.CGRectMakeWithDictionaryRepresentation.restype = ctypes.c_bool
    cf.CFArrayGetCount.argtypes = [ctypes.c_void_p]
    cf.CFArrayGetCount.restype = ctypes.c_long
    cf.CFArrayGetValueAtIndex.argtypes = [ctypes.c_void_p, ctypes.c_long]
    cf.CFArrayGetValueAtIndex.restype = ctypes.c_void_p
    cf.CFDictionaryGetValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    cf.CFDictionaryGetValue.restype = ctypes.c_void_p
    cf.CFStringCreateWithCString.argtypes = [
        ctypes.c_void_p,
        ctypes.c_char_p,
        ctypes.c_uint32,
    ]
    cf.CFStringCreateWithCString.restype = ctypes.c_void_p
    cf.CFStringGetLength.argtypes = [ctypes.c_void_p]
    cf.CFStringGetLength.restype = ctypes.c_long
    cf.CFStringGetMaximumSizeForEncoding.argtypes = [ctypes.c_long, ctypes.c_uint32]
    cf.CFStringGetMaximumSizeForEncoding.restype = ctypes.c_long
    cf.CFStringGetCString.argtypes = [
        ctypes.c_void_p,
        ctypes.c_char_p,
        ctypes.c_long,
        ctypes.c_uint32,
    ]
    cf.CFStringGetCString.restype = ctypes.c_bool
    cf.CFNumberGetValue.argtypes = [ctypes.c_void_p, ctypes.c_long, ctypes.c_void_p]
    cf.CFNumberGetValue.restype = ctypes.c_bool
    cf.CFRelease.argtypes = [ctypes.c_void_p]
    cf.CFRelease.restype = None
    return cg, cf


def _cf_dict_str(cf: Any, mapping: Any, key: Any) -> str | None:
    value = cf.CFDictionaryGetValue(mapping, key)
    if not value:
        return None
    length = cf.CFStringGetLength(value)
    buf_size = cf.CFStringGetMaximumSizeForEncoding(length, _CF_STRING_ENCODING_UTF8) + 1
    buf = ctypes.create_string_buffer(buf_size)
    if not cf.CFStringGetCString(value, buf, buf_size, _CF_STRING_ENCODING_UTF8):
        return None
    return buf.value.decode("utf-8", "replace")


def _cf_dict_int(cf: Any, mapping: Any, key: Any) -> int | None:
    value = cf.CFDictionaryGetValue(mapping, key)
    if not value:
        return None
    out = ctypes.c_int64()
    if not cf.CFNumberGetValue(value, _CF_NUMBER_SINT64_TYPE, ctypes.byref(out)):
        return None
    return int(out.value)


def _cf_dict_float(cf: Any, mapping: Any, key: Any) -> float | None:
    value = cf.CFDictionaryGetValue(mapping, key)
    if not value:
        return None
    out = ctypes.c_double()
    if not cf.CFNumberGetValue(value, _CF_NUMBER_FLOAT64_TYPE, ctypes.byref(out)):
        return None
    return float(out.value)


def _is_point_unoccluded(px: float, py: float, outer_bounds: Bounds) -> bool:
    """Return True only when the topmost visible window at `(px, py)` matches `outer_bounds`."""
    if sys.platform != "darwin":
        return False
    try:
        cg, cf = _load_event_libs()
    except (OSError, AttributeError):
        return False
    keys: list[Any] = []
    windows = cg.CGWindowListCopyWindowInfo(
        _CG_WINDOW_LIST_OPTION_ON_SCREEN_ONLY | _CG_WINDOW_LIST_EXCLUDE_DESKTOP_ELEMENTS,
        _CG_NULL_WINDOW_ID,
    )
    if not windows:
        return False
    try:
        def _key(name: bytes) -> Any:
            item = cf.CFStringCreateWithCString(None, name, _CF_STRING_ENCODING_UTF8)
            if item:
                keys.append(item)
            return item

        key_layer = _key(b"kCGWindowLayer")
        key_alpha = _key(b"kCGWindowAlpha")
        key_bounds = _key(b"kCGWindowBounds")
        key_owner = _key(b"kCGWindowOwnerName")
        if not (key_layer and key_alpha and key_bounds and key_owner):
            return False

        wx, wy, ww, wh = outer_bounds
        count = cf.CFArrayGetCount(windows)
        for idx in range(count):
            info = cf.CFArrayGetValueAtIndex(windows, idx)
            if not info:
                continue
            layer = _cf_dict_int(cf, info, key_layer)
            if layer is not None and layer < 0:
                continue
            alpha = _cf_dict_float(cf, info, key_alpha)
            if alpha is not None and alpha <= 0.01:
                continue
            bounds_dict = cf.CFDictionaryGetValue(info, key_bounds)
            if not bounds_dict:
                continue
            rect = _CGRect()
            if not cg.CGRectMakeWithDictionaryRepresentation(bounds_dict, ctypes.byref(rect)):
                continue
            rx, ry, rw, rh = rect.origin.x, rect.origin.y, rect.size.width, rect.size.height
            if not (rx <= px <= rx + rw and ry <= py <= ry + rh):
                continue
            owner = _cf_dict_str(cf, info, key_owner)
            return (
                owner == "Simulator"
                and abs(rx - wx) <= 2.0
                and abs(ry - wy) <= 2.0
                and abs(rw - ww) <= 2.0
                and abs(rh - wh) <= 2.0
            )
        return False
    finally:
        for item in keys:
            cf.CFRelease(item)
        cf.CFRelease(windows)


def _post_mac_click(px: float, py: float) -> None:
    try:
        cg, cf = _load_event_libs()
    except (OSError, AttributeError) as exc:
        raise SimulatorError(words.SIMULATOR_NOT_RESPONDING, status_code=502) from exc
    point = _CGPoint(px, py)
    for event_type in (_CG_EVENT_LEFT_MOUSE_DOWN, _CG_EVENT_LEFT_MOUSE_UP):
        event = cg.CGEventCreateMouseEvent(None, event_type, point, _CG_MOUSE_BUTTON_LEFT)
        if not event:
            raise SimulatorError(words.SIMULATOR_NOT_RESPONDING, status_code=502)
        try:
            cg.CGEventPost(_CG_HID_EVENT_TAP, event)
        finally:
            cf.CFRelease(event)


def _post_key(
    cg: Any,
    cf: Any,
    keycode: int,
    unicode_chars: tuple[int, Any] | None,
) -> None:
    for down in (True, False):
        event = cg.CGEventCreateKeyboardEvent(None, keycode, down)
        if not event:
            raise SimulatorError(words.SIMULATOR_NOT_RESPONDING, status_code=502)
        try:
            if unicode_chars is not None:
                count, buf = unicode_chars
                cg.CGEventKeyboardSetUnicodeString(event, count, buf)
            cg.CGEventPost(_CG_HID_EVENT_TAP, event)
        finally:
            cf.CFRelease(event)


def _post_mac_text(text: str) -> None:
    try:
        cg, cf = _load_event_libs()
    except (OSError, AttributeError) as exc:
        raise SimulatorError(words.SIMULATOR_NOT_RESPONDING, status_code=502) from exc
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    for ch in normalized:
        if ch == "\n":
            _post_key(cg, cf, _KEY_RETURN, None)
        elif ch == "\t":
            _post_key(cg, cf, _KEY_TAB, None)
        else:
            raw = ch.encode("utf-16-le")
            count = len(raw) // 2
            buf = (ctypes.c_uint16 * count).from_buffer_copy(raw)
            _post_key(cg, cf, 0, (count, buf))


async def _terminate(process: asyncio.subprocess.Process) -> None:
    for sig, patience in ((signal.SIGTERM, 2.0), (native.force, None)):
        try:
            native.signal_tree(process.pid, sig)
        except OSError:
            pass
        try:
            await asyncio.wait_for(process.wait(), patience)
            break
        except TimeoutError:
            continue


async def _run_subprocess(argv: list[str], timeout: float) -> tuple[int, str, str]:
    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
    except FileNotFoundError as exc:
        raise SimulatorError(words.NO_SIMULATOR, status_code=503) from exc
    try:
        out, err = await asyncio.wait_for(process.communicate(), timeout)
    except BaseException as exc:
        await _terminate(process)
        if isinstance(exc, TimeoutError):
            raise SimulatorError(
                f"{argv[0]} timed out after {span(timeout)}.",
                status_code=504,
            ) from exc
        raise
    return process.returncode or 0, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


class SimulatorService:
    """Lists iOS simulators, reuses free booted ones, and dispatches Mac input."""

    def __init__(
        self,
        *,
        run_cmd: RunCmd | None = None,
        in_use_by: Callable[[], Mapping[str, str]] | None = None,
        accessibility_check: Callable[[], bool] | None = None,
        dispatch: DispatchInput | None = None,
    ) -> None:
        self._run_cmd: RunCmd = run_cmd or _run_subprocess
        self._in_use_by = in_use_by
        self._accessibility_check = accessibility_check or check_accessibility
        self._dispatch = dispatch
        self._claims: dict[str, str] = {}
        self._boot_lock = asyncio.Lock()
        self._input_lock = asyncio.Lock()

    def _owners(self) -> dict[str, str]:
        if self._in_use_by is not None:
            return dict(self._in_use_by())
        return dict(self._claims)

    def claim(self, udid: str, session_id: str) -> None:
        clean_udid = _validate_udid(udid)
        existing = self._claims.get(clean_udid)
        if existing is not None and existing != session_id:
            raise SimulatorConflictError("This simulator is already in use by another session.")
        for held_udid, owner in list(self._claims.items()):
            if owner == session_id and held_udid != clean_udid:
                del self._claims[held_udid]
        self._claims[clean_udid] = session_id

    def release_session(self, session_id: str) -> None:
        for held_udid, owner in list(self._claims.items()):
            if owner == session_id:
                del self._claims[held_udid]

    def release_udid(self, udid: str) -> None:
        self._claims.pop(_validate_udid(udid), None)

    def _with_owner(self, sim: SimulatorInfo, session_id: str | None) -> SimulatorInfo:
        if session_id is None or self._in_use_by is not None:
            return sim
        self.claim(sim.udid, session_id)
        return sim.model_copy(update={"in_use_by_session": session_id, "is_free": False})

    async def _all_devices(self) -> list[SimulatorInfo]:
        code, out, err = await self._run_cmd(
            ["xcrun", "simctl", "list", "devices", "available", "--json"],
            _SIMCTL_TIMEOUT,
        )
        if code != 0:
            raise SimulatorError(
                words.program_failed("Couldn’t list iOS simulators.", err or out),
                status_code=503,
            )
        return parse_simctl_devices(out, self._owners())

    async def list_simulators(self) -> list[SimulatorInfo]:
        return (await self._all_devices())[:MAX_SIMULATORS]

    async def _boot_device(self, sim: SimulatorInfo, session_id: str | None) -> SimulatorBootResult:
        code, out, err = await self._run_cmd(["xcrun", "simctl", "boot", sim.udid], _BOOT_TIMEOUT)
        if code != 0:
            raise SimulatorError(
                words.program_failed("Couldn’t boot the simulator.", err or out),
                status_code=500,
            )
        booted = sim.model_copy(update={"state": "Booted"})
        return SimulatorBootResult(simulator=self._with_owner(booted, session_id), reused=False)

    async def boot(
        self,
        udid: str | None = None,
        *,
        confirm_second: bool = False,
        session_id: str | None = None,
    ) -> SimulatorBootResult:
        clean_udid = _validate_udid(udid) if udid is not None else None
        async with self._boot_lock:
            sims = await self._all_devices()
            free_booted = [sim for sim in sims if sim.state == "Booted" and sim.is_free]
            free_booting = [sim for sim in sims if sim.state == "Booting" and sim.is_free]

            if clean_udid is not None:
                target = next((sim for sim in sims if sim.udid == clean_udid), None)
                if target is None:
                    raise SimulatorNotFoundError(words.NO_SIMULATOR)
                same_owner = session_id is not None and target.in_use_by_session == session_id
                if target.state == "Booted":
                    if target.is_free or same_owner:
                        return SimulatorBootResult(
                            simulator=self._with_owner(target, session_id),
                            reused=True,
                        )
                    if free_booted and not confirm_second:
                        raise SimulatorConflictError(
                            words.simulator_already_booted(free_booted[0].name),
                            existing=free_booted[0],
                        )
                    raise SimulatorConflictError(
                        f"{target.name} is already in use by another session.",
                        existing=target,
                    )
                if not target.is_free and not same_owner:
                    raise SimulatorConflictError(
                        f"{target.name} is already in use by another session.",
                        existing=target,
                    )
                if free_booted and not confirm_second:
                    raise SimulatorConflictError(
                        words.simulator_already_booted(free_booted[0].name),
                        existing=free_booted[0],
                    )
                if target.state == "Booting":
                    raise SimulatorConflictError(
                        f"{target.name} is already starting.",
                        existing=target,
                    )
                if free_booting and not confirm_second:
                    raise SimulatorConflictError(
                        f"{free_booting[0].name} is already starting.",
                        existing=free_booting[0],
                    )
                return await self._boot_device(target, session_id)

            if session_id is not None:
                own_booted = [
                    sim for sim in sims if sim.state == "Booted" and sim.in_use_by_session == session_id
                ]
                if own_booted:
                    return SimulatorBootResult(simulator=own_booted[0], reused=True)
                own_booting = [
                    sim for sim in sims if sim.state == "Booting" and sim.in_use_by_session == session_id
                ]
                if own_booting:
                    raise SimulatorConflictError(
                        f"{own_booting[0].name} is already starting.",
                        existing=own_booting[0],
                    )
            if free_booted:
                return SimulatorBootResult(
                    simulator=self._with_owner(free_booted[0], session_id),
                    reused=True,
                )
            if free_booting:
                raise SimulatorConflictError(
                    f"{free_booting[0].name} is already starting.",
                    existing=free_booting[0],
                )
            shutdown = [sim for sim in sims if sim.state == "Shutdown" and sim.is_free]
            if not shutdown:
                if not sims:
                    raise SimulatorNotFoundError(words.NO_SIMULATOR)
                raise SimulatorConflictError("All available simulators are already in use.")
            return await self._boot_device(shutdown[0], session_id)

    async def _require_booted(self, udid: str) -> SimulatorInfo:
        clean_udid = _validate_udid(udid)
        sims = await self._all_devices()
        target = next((sim for sim in sims if sim.udid == clean_udid), None)
        if target is None:
            raise SimulatorNotFoundError(words.NO_SIMULATOR)
        if target.state != "Booted":
            raise SimulatorConflictError(f"{target.name} isn’t booted.", existing=target)
        return target

    async def _focus_window(self, title: str) -> None:
        code, out, err = await self._run_cmd(
            ["/usr/bin/osascript", "-e", _FOCUS_WINDOW_SCRIPT, "--", title],
            _OSASCRIPT_TIMEOUT,
        )
        if code != 0:
            if _is_accessibility_error(f"{err}\n{out}"):
                raise SimulatorAccessibilityError(words.SIMULATOR_ACCESSIBILITY_MISSING)
            raise SimulatorError(words.SIMULATOR_NOT_RESPONDING, status_code=409)

    async def _dispatch_mac(
        self,
        simulator: SimulatorInfo,
        point: tuple[float, float] | None,
        text: str | None,
    ) -> None:
        code, out, err = await self._run_cmd(
            ["/usr/bin/osascript", "-e", _LIST_WINDOWS_SCRIPT],
            _OSASCRIPT_TIMEOUT,
        )
        if code != 0:
            if _is_accessibility_error(f"{err}\n{out}"):
                raise SimulatorAccessibilityError(words.SIMULATOR_ACCESSIBILITY_MISSING)
            raise SimulatorError(words.SIMULATOR_NOT_RESPONDING, status_code=409)
        window = find_simulator_window_match(parse_simulator_windows(out), simulator)
        screen_point: tuple[float, float] | None = None
        if point is not None:
            if window.content_bounds is None:
                raise SimulatorError(words.SIMULATOR_NOT_RESPONDING, status_code=409)
            screen_point = map_normalized_point(point[0], point[1], window.content_bounds)
        await self._focus_window(window.title)
        if screen_point is not None:
            px, py = screen_point
            unoccluded = await asyncio.to_thread(_is_point_unoccluded, px, py, window.outer_bounds)
            if not unoccluded:
                raise SimulatorError(words.SIMULATOR_NOT_RESPONDING, status_code=409)
            await asyncio.to_thread(_post_mac_click, px, py)
        if text:
            await asyncio.to_thread(_post_mac_text, text)

    async def tap(
        self,
        udid: str,
        x: float,
        y: float,
        text: str | None = None,
    ) -> None:
        nx, ny = _validate_point(x, y)
        clean_text = _validate_text(text)
        async with self._input_lock:
            target = await self._require_booted(udid)
            if not self._accessibility_check():
                raise SimulatorAccessibilityError(words.SIMULATOR_ACCESSIBILITY_MISSING)
            if self._dispatch is not None:
                await self._dispatch(target, nx, ny, clean_text)
                return
            await self._dispatch_mac(target, (nx, ny), clean_text)

    async def type_text(self, udid: str, text: str) -> None:
        clean_text = _validate_text(text)
        if not clean_text:
            raise SimulatorInputError("Enter text to type.")
        async with self._input_lock:
            target = await self._require_booted(udid)
            if not self._accessibility_check():
                raise SimulatorAccessibilityError(words.SIMULATOR_ACCESSIBILITY_MISSING)
            if self._dispatch is not None:
                await self._dispatch(target, None, None, clean_text)
                return
            await self._dispatch_mac(target, None, clean_text)
