"""One reading for the plan table, work, night plans and Terminal."""
from __future__ import annotations

import functools
import math
import re
import sys
import time
from datetime import datetime, timedelta, tzinfo
from typing import Any

from . import i18n


@functools.lru_cache(maxsize=1)
def _mac_uses_24_hour() -> bool:
    """Whether macOS is set to a 24-hour clock."""
    if sys.platform == "win32":
        import ctypes

        form = ctypes.create_unicode_buffer(80)
        short_time = 0x79
        ctypes.windll.kernel32.GetLocaleInfoEx(None, short_time, form, len(form))
        return "H" in re.sub(r"'[^']*'", "", form.value)
    if sys.platform != "darwin":
        from . import on_linux

        return on_linux.uses_24_hour_clock()
    try:
        import ctypes
        from ctypes import c_char_p, c_size_t, c_void_p

        ctypes.CDLL("/System/Library/Frameworks/Foundation.framework/Foundation")
        objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
        for name in ("objc_getClass", "sel_registerName", "objc_autoreleasePoolPush"):
            getattr(objc, name).restype = c_void_p
        objc.objc_getClass.argtypes = [c_char_p]
        objc.sel_registerName.argtypes = [c_char_p]
        objc.objc_autoreleasePoolPop.argtypes = [c_void_p]
        objc.objc_autoreleasePoolPop.restype = None

        def send(to: Any, sel: str, *args: Any, takes: tuple[Any, ...] = (), gives: Any = c_void_p) -> Any:
            if isinstance(to, str):
                to = objc.objc_getClass(to.encode())
            fn = ctypes.CFUNCTYPE(gives, c_void_p, c_void_p, *takes)(("objc_msgSend", objc))
            return fn(to, objc.sel_registerName(sel.encode()), *args)

        pool = objc.objc_autoreleasePoolPush()
        try:
            locale = send("NSLocale", "currentLocale")
            template = send("NSString", "stringWithUTF8String:", b"j", takes=(c_char_p,))
            if not locale or not template:
                return False
            fmt = send(
                "NSDateFormatter",
                "dateFormatFromTemplate:options:locale:",
                template,
                0,
                locale,
                takes=(c_void_p, c_size_t, c_void_p),
            )
            raw = send(fmt, "UTF8String", gives=c_char_p) if fmt else None
            if not raw:
                return False
            clean = re.sub(r"'[^']*'", "", raw.decode("utf-8", "ignore"))
            return "H" in clean or "k" in clean
        finally:
            objc.objc_autoreleasePoolPop(pool)
    except (OSError, AttributeError):
        return False


def uses_24_hour_clock() -> bool:
    return i18n.CURRENT_LOCALE.get() != "en" or _mac_uses_24_hour()


def rank(name: str) -> int:
    lower = name.lower()
    if name == "Week":
        return 6
    for rank, parts in ((5, ("month",)), (4, ("seven day", "week")), (3, ("day",)), (2, ("hour",)), (1, ("minute",))):
        if any(part in lower for part in parts):
            return rank
    return 0


def span(usage: dict[str, Any], now: float) -> dict[str, Any]:
    used, resets = usage.get("used") or 0, usage.get("resets_at")
    if not isinstance(resets, (int, float)) or not 0 < resets < 253402214400:
        resets = None
    if resets and resets <= now:
        return {"name": usage["name"], "state": "started_over", "used": None, "resets_at": None}
    # Only a full one says "Used up", so 99.6 percent stays 99. What is left is rounded down, as the
    # agents do it: of 12.9 percent there are 12.
    state = "used_up" if used >= 1 else "used"
    percent = 100 if used >= 1 else min(99, max(0, 100 - math.floor((1 - used) * 100 + 1e-6)))
    return {"name": usage["name"], "state": state, "used": percent, "resets_at": resets}


def moment(timestamp: float, now: float, military: bool, form: str = "column", tz: tzinfo | None = None) -> str:
    at, today = datetime.fromtimestamp(timestamp, tz), datetime.fromtimestamp(now, tz).date()
    clock = i18n.clock(at, military)
    if at.date() == today:
        if form == "sentence":
            return i18n.t("hyg.limits.today_at", "today at {time}", time=clock) # words: draft
        if form == "since":
            return i18n.t("hyg.limits.today_since", "today, {time}", time=clock) # words: draft
        return i18n.t("hyg.limits.today", "Today, {time}", time=clock) # words: draft
    if at.date() == today + timedelta(days=1):
        if form != "column":
            return i18n.t("hyg.limits.tomorrow_at", "tomorrow at {time}", time=clock) # words: draft
        return i18n.t("hyg.limits.tomorrow", "Tomorrow, {time}", time=clock) # words: draft
    day = at.strftime("%a") if i18n.CURRENT_LOCALE.get() == "en" else i18n.date(at, True)
    return f"{day}, {i18n.date(at, False)}, {clock}"


def title(name: str) -> str:
    words = name.split()
    if name == "Week":
        return i18n.t("hyg.limits.week", "Week") # words: draft
    if len(words) > 2 and words[:2] == ["seven", "day"]:
        model = " ".join(word.capitalize() for word in words[2:])
        return i18n.t("hyg.limits.week_of", "Week, {model}", model=model) # words: draft
    return name


def amount(span: dict[str, Any]) -> str:
    match span["state"]:
        case "used":
            return i18n.t("hyg.limits.used", "{percent}% used", percent=span["used"]) # words: draft
        case "used_up":
            return i18n.t("hyg.limits.used_up", "Used up") # words: draft
        case _:
            return i18n.t("hyg.limits.unchecked", "limit reset, not checked yet") # words: draft


def used(share: float) -> str:
    return amount(span({"name": "Week", "used": share}, 0))


def line(span: dict[str, Any], now: float, military: bool) -> str:
    value = amount(span)
    line = f"{title(span['name'])}: {value}"
    if span["resets_at"]:
        line = i18n.t("hyg.limits.resets_after", "{line}, resets {moment}", line=line, moment=moment(span["resets_at"], now, military, "sentence")) # words: draft
    return line


def reset(timestamp: float, now: datetime | None = None, tz: tzinfo | None = None) -> str:
    return moment(timestamp, now.timestamp() if now else time.time(), uses_24_hour_clock(), "sentence", tz)


def reading(usage: dict[str, Any]) -> str:
    now = time.time()
    return line(span(usage, now), now, uses_24_hour_clock())
