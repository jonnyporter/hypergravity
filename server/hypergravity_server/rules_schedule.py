"""Schedule math across DST transitions, sleep coalescing, and deterministic sentence parsing."""

from __future__ import annotations

import calendar
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .files.hiding import has_secret
from .rules_file import (
    DEFAULT_GITHUB_INTERVAL,
    DEFAULT_MAX_CONSECUTIVE_FAILURES,
    DEFAULT_MAX_MINUTES,
    DEFAULT_MAX_RUNS_PER_DAY,
    DEFAULT_MAX_TOKENS,
    GITHUB_INTERVAL_RANGE,
    MAX_LABELS,
    MAX_SENTENCE_LEN,
    MISSED_POLICIES,
    SCHEMA_VERSION,
    TIME_RE,
    WEEKDAYS,
    RuleMayDo,
    RuleSecretError,
    RuleSpec,
    RuleStep,
    RuleStop,
    RuleWhen,
    RuleWhere,
    RuleWho,
    validate_rule,
)

DEFAULT_GRACE_SECONDS = 120
MAX_COUNTED_MISSED = 1000
DEFAULT_WEEKLY_TIME = "09:00"
_MAX_SEARCH_YEARS = 9
_MAX_BRACKET_HOURS = 24
_MAX_NAME_LEN = 48
_MAX_SLUG_LEN = 63

# words: draft
DST_GAP_NOTE = "Clocks skip this time in spring, so it runs at the next valid time."
# words: draft
DST_FOLD_NOTE = "Clocks repeat this time in fall, so it runs once on the first occurrence."
# words: draft
MISSED_SKIPPED_NOTE = "Skipped while the computer was asleep"
# words: draft
MISSED_ONCE_NOTE = "Ran once after the computer woke up"
# words: draft
UNRECOGNIZED_SCHEDULE_NOTE = "Couldn’t recognize when to run this rule. Pick a schedule or event below."
# words: draft
DEFAULT_TIME_NOTE = "Set to 9:00 AM because no time was given."

DstKind = Literal["gap", "fold"]

_DAY_NAMES: dict[str, str] = {
    "mon": "mon",
    "monday": "mon",
    "mondays": "mon",
    "tue": "tue",
    "tues": "tue",
    "tuesday": "tue",
    "tuesdays": "tue",
    "wed": "wed",
    "wednesday": "wed",
    "wednesdays": "wed",
    "thu": "thu",
    "thur": "thu",
    "thurs": "thu",
    "thursday": "thu",
    "thursdays": "thu",
    "fri": "fri",
    "friday": "fri",
    "fridays": "fri",
    "sat": "sat",
    "saturday": "sat",
    "saturdays": "sat",
    "sun": "sun",
    "sunday": "sun",
    "sundays": "sun",
}
_DAY_WORD = "|".join(sorted(_DAY_NAMES, key=len, reverse=True))
_DAY_RANGE_RE = re.compile(rf"\b({_DAY_WORD})\s*(?:-|to|through)\s*({_DAY_WORD})\b", re.IGNORECASE)
_DAY_TOKEN_RE = re.compile(rf"\b({_DAY_WORD})\b", re.IGNORECASE)

_CRON_BOUNDS: dict[str, tuple[int, int]] = {
    "minute": (0, 59),
    "hour": (0, 23),
    "dom": (1, 31),
    "month": (1, 12),
    "dow": (0, 6),
}
_MONTH_MAX_DAYS: dict[int, int] = {
    1: 31,
    2: 29,
    3: 31,
    4: 30,
    5: 31,
    6: 30,
    7: 31,
    8: 31,
    9: 30,
    10: 31,
    11: 30,
    12: 31,
}

_TIME_PART = (
    r"(?:(?:12(?::00)?\s+)?(?:midnight|noon)|([01]?\d|2[0-3])(?::([0-5]\d))?\s*(a\.?m\.?|p\.?m\.?)?)"
    r"(?:\s+(?:in\s+the\s+(morning|afternoon|evening)|at\s+(night)))?"
)
_ZONE_PREFIX_RE = re.compile(
    r"^(?:(?:in|tz)\s+)?(UTC|GMT|[A-Za-z][A-Za-z0-9_+-]*/[A-Za-z0-9_+-]+(?:/[A-Za-z0-9_+-]+)?)(?:\s*[,;:]\s*|\s+|$)",
    re.IGNORECASE,
)
_ZONE_SUFFIX_RE = re.compile(
    r"\s+(?:(?:in|tz)\s+)?(UTC|GMT|[A-Za-z][A-Za-z0-9_+-]*/[A-Za-z0-9_+-]+(?:/[A-Za-z0-9_+-]+)?)\s*$",
    re.IGNORECASE,
)
_BAD_TIME_TAIL_RE = re.compile(r"^at\s+\d", re.IGNORECASE)
_DAY_SEP = r"(?:\s*,\s*(?:and|or)\s+|\s*,\s*|\s+and\s+|\s*-\s*|\s+(?:to|through)\s+)"
_LEAD_END = r"(?:\s*[,;]\s*|\s*:(?!\d)\s*|\s+|$)"
_INTERVAL_DAYS = (
    r"(weekdays?|weekends?|"
    + rf"(?:{_DAY_WORD})(?:{_DAY_SEP}(?:{_DAY_WORD}))*)"
)
_DAY_GROUP = (
    r"(?:weekdays?|business\s+days?|weekends?|days?|daily|mornings?|evenings?|nights?|nightly|"
    rf"(?:{_DAY_WORD})(?:{_DAY_SEP}(?:{_DAY_WORD}))*)"
)
_BARE_AMBIGUOUS_DAYS = frozenset({"day", "days", "morning", "mornings", "evening", "evenings", "night", "nights"})
_LEAD_SCHEDULE_RE = re.compile(
    rf"^(?:(every|each|on)\s+)?({_DAY_GROUP})(?:\s+at\s+{_TIME_PART})?{_LEAD_END}",
    re.IGNORECASE,
)
_TRAIL_SCHEDULE_RE = re.compile(
    rf"(?:\s*[,;]\s*|\s+)(?:(every|each|on)\s+)?({_DAY_GROUP})(?:\s+at\s+{_TIME_PART})?\s*$",
    re.IGNORECASE,
)
_LEAD_INTERVAL_RE = re.compile(
    r"^(?:every\s+(\d+)\s*(minute|minutes|min|mins|hour|hours|hr|hrs)|(hourly|every\s+hour|every\s+minute))"
    rf"(?:\s+on\s+{_INTERVAL_DAYS})?(?:\s*[,;:]\s*|\s+|$)",
    re.IGNORECASE,
)
_TRAIL_INTERVAL_RE = re.compile(
    r"(?:\s*[,;]\s*|\s+)(?:every\s+(\d+)\s*(minute|minutes|min|mins|hour|hours|hr|hrs)|(hourly|every\s+hour|every\s+minute))"
    rf"(?:\s+on\s+{_INTERVAL_DAYS})?\s*$",
    re.IGNORECASE,
)
_LEAD_MONTHLY_RE = re.compile(
    rf"^(?:monthly\s+on\s+(?:the\s+)?(\d{{1,2}})(?:st|nd|rd|th)?|on\s+the\s+(\d{{1,2}})(?:st|nd|rd|th)?\s+of\s+(?:every|each)\s+month)"
    rf"(?:\s+at\s+{_TIME_PART})?{_LEAD_END}",
    re.IGNORECASE,
)
_LEAD_WEEKLY_RE = re.compile(
    rf"^(?:every\s+week|weekly)(?:\s+on\s+((?:{_DAY_WORD})(?:{_DAY_SEP}(?:{_DAY_WORD}))*))?"
    rf"(?:\s+at\s+{_TIME_PART})?{_LEAD_END}",
    re.IGNORECASE,
)

_NEGATION_PREFIX = r"(?<!don't )(?<!do not )(?<!never )(?<!without )(?<!not )"
_SLEEP_SKIP_RE = re.compile(
    rf"(?:,\s*)?{_NEGATION_PREFIX}\b(?:skip\s+(?:if|when|while)\s+(?:the\s+mac\s+|mac\s+)?(?:is\s+)?(?:asleep|slept)|skip\s+missed(?:\s+runs?)?)\b(?:\s*,)?",
    re.IGNORECASE,
)
_SLEEP_ONCE_RE = re.compile(
    rf"(?:,\s*)?{_NEGATION_PREFIX}\b(?:run\s+once\s+(?:if|when)\s+(?:missed|asleep)|once\s+if\s+(?:missed|asleep)|coalesce\s+missed)\b(?:\s*,)?",
    re.IGNORECASE,
)
_BRANCH_RE = re.compile(r"(?:on|into|for)\s+(?:the\s+)?([A-Za-z0-9][A-Za-z0-9._/-]{0,127})(?:\s+branch)?", re.IGNORECASE)
_LABELS_RE = re.compile(r"\blabeled\s+(.+?)(?=\s*(?:;|\bthen\b|$))", re.IGNORECASE)
_LABEL_ATOM = r'''(?:"[^"]{1,64}"|'[^']{1,64}'|[^\s,;"']+)'''
_OXFORD_LABELED_CLAUSE_RE = re.compile(
    rf"^(?:when|whenever|on)\s+(.+?\blabeled\s+{_LABEL_ATOM}(?:\s*,\s*{_LABEL_ATOM})*\s*,\s*(?:and|or)\s+{_LABEL_ATOM}"
    rf"(?:\s+(?:by|from|every|on|for)\b[^,;:]*)?)(?:\s*[,;:]\s*|\s+then\s+|$)(.*)$",
    re.IGNORECASE,
)
_QUOTED_RE = re.compile(r'"([^"]{1,64})"|\'([^\']{1,64})\'')
_SAFE_BRANCH_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}", re.ASCII)
_NON_SLUG_RE = re.compile(r"[^a-z0-9]+")

_AGENT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("claude", re.compile(r"\bclaude(?:\s+code)?\b", re.IGNORECASE)),
    ("codex", re.compile(r"\bcodex\b", re.IGNORECASE)),
    ("antigravity", re.compile(r"\bantigravity\b", re.IGNORECASE)),
    ("opencode", re.compile(r"\bopencode\b", re.IGNORECASE)),
    ("kiro", re.compile(r"\bkiro(?:-cli)?\b", re.IGNORECASE)),
    ("copilot", re.compile(r"\b(?:github\s+)?copilot\b", re.IGNORECASE)),
    ("grok", re.compile(r"\bgrok(?:\s+build)?\b", re.IGNORECASE)),
    ("local", re.compile(r"\b(?:local\s+model|model\s+on\s+this\s+mac|qwen\d*)\b", re.IGNORECASE)),
)
_COMMAND_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ruff format --check", re.compile(r"\bruff\s+format\s+--check\b", re.IGNORECASE)),
    ("ruff check", re.compile(r"\bruff\s+check\b", re.IGNORECASE)),
    ("pytest", re.compile(r"\bpytest\b", re.IGNORECASE)),
    ("npm run typecheck", re.compile(r"\bnpm\s+run\s+typecheck\b", re.IGNORECASE)),
    ("npm run lint", re.compile(r"\bnpm\s+run\s+lint\b", re.IGNORECASE)),
    ("npm run build", re.compile(r"\bnpm\s+run\s+build\b", re.IGNORECASE)),
    ("npm test", re.compile(r"\bnpm\s+test\b", re.IGNORECASE)),
    ("swift test", re.compile(r"\bswift\s+test\b", re.IGNORECASE)),
    ("cargo test", re.compile(r"\bcargo\s+test\b", re.IGNORECASE)),
    ("go test", re.compile(r"\bgo\s+test\b", re.IGNORECASE)),
    ("make test", re.compile(r"\bmake\s+test\b", re.IGNORECASE)),
)
_GATE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("merge", re.compile(rf"{_NEGATION_PREFIX}\bmerge\b(?!\s+conflict)", re.IGNORECASE)),
    ("push", re.compile(rf"{_NEGATION_PREFIX}\bpush\b", re.IGNORECASE)),
    ("publish", re.compile(rf"{_NEGATION_PREFIX}\bpublish\b", re.IGNORECASE)),
    (
        "send",
        re.compile(
            rf"{_NEGATION_PREFIX}\bsend\s+(?:an?\s+|the\s+)?(?:email|message|reply|comment|slack|webhook|text|note)\b",
            re.IGNORECASE,
        ),
    ),
    ("buy", re.compile(rf"{_NEGATION_PREFIX}\b(?:buy|purchase)\b", re.IGNORECASE)),
    ("delete", re.compile(rf"{_NEGATION_PREFIX}\bdelete\b", re.IGNORECASE)),
    (
        "change_rule",
        re.compile(
            rf"{_NEGATION_PREFIX}\b(?:change|edit|update|modify)\s+(?:the\s+|this\s+)?(?:rules?|agents\.md|claude\.md)\b",
            re.IGNORECASE,
        ),
    ),
)
_READ_ONLY_RE = re.compile(
    r"\b(?:read[- ]only|only\s+answer|just\s+answer|only\s+summarize|just\s+summarize|ask\s+only|only\s+report)\b",
    re.IGNORECASE,
)
_PLAN_ONLY_RE = re.compile(
    r"\b(?:plan\s+only|only\s+plan|draft\s+a\s+plan|make\s+a\s+plan|write\s+a\s+plan)\b",
    re.IGNORECASE,
)
_SAME_SESSION_RE = re.compile(r"\b(?:same\s+session|reuse\s+(?:the\s+)?session)\b", re.IGNORECASE)
_NOTIFY_RE = re.compile(r"\b(?:notify|alert|tell\s+me|send\s+(?:me\s+)?a\s+summary)\b", re.IGNORECASE)
_PURE_CHECK_RE = re.compile(r"^run\s+(?:the\s+)?([a-z0-9_ -]+?)(?:\s+with\s+[a-z0-9_ -]+)?$", re.IGNORECASE)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class RuleScheduleError(ValueError):
    """Raised when a schedule definition, timestamp, or sentence cannot be processed."""


@dataclass(frozen=True)
class ScheduledSlot:
    at: datetime
    local: datetime
    slot_key: str
    dst_kind: DstKind | None = None
    dst_note: str | None = None


@dataclass(frozen=True)
class DueDecision:
    action: Literal["wait", "run", "skip"]
    run_slot: ScheduledSlot | None
    next_due_at: ScheduledSlot | None
    missed_count: int = 0
    missed_truncated: bool = False
    log_quiet: bool = False
    note: str | None = None


@dataclass(frozen=True)
class RulePreview:
    recognized: bool
    spec: RuleSpec | None
    parts: dict[str, Any]
    last_three_runs: tuple[str, ...]
    dst_kind: DstKind | None
    dst_note: str | None
    parse_note: str | None
    source: str = "parser"

    def to_dict(self) -> dict[str, Any]:
        return {
            "recognized": self.recognized,
            "parts": self.parts,
            "last_three_runs": list(self.last_three_runs),
            "dst_kind": self.dst_kind,
            "dst_note": self.dst_note,
            "parse_note": self.parse_note,
            "source": self.source,
        }


@dataclass(frozen=True)
class _SchedulePlan:
    tz: ZoneInfo
    days: frozenset[int] | None
    times: tuple[tuple[int, int], ...]
    months: frozenset[int] = frozenset()
    doms: frozenset[int] = frozenset()
    dows: frozenset[int] = frozenset()
    dom_star: bool = True
    dow_star: bool = True

    def matches_date(self, day: date) -> bool:
        if self.days is not None:
            return day.weekday() in self.days
        if day.month not in self.months:
            return False
        dom_ok = day.day in self.doms
        cron_dow = (day.weekday() + 1) % 7
        dow_ok = cron_dow in self.dows
        # Standard cron ORs day-of-month and day-of-week when both are restricted.
        if not self.dom_star and not self.dow_star:
            return dom_ok or dow_ok
        return dom_ok and dow_ok

    def can_match(self) -> bool:
        if self.days is not None:
            return bool(self.days)
        if not self.months:
            return False
        if not self.dom_star and self.dow_star:
            max_day = max(_MONTH_MAX_DAYS[m] for m in self.months)
            return min(self.doms) <= max_day
        return True


def _as_utc(value: datetime, name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise RuleScheduleError(f"Field '{name}' must be a timezone-aware datetime.")
    return value.astimezone(UTC)


def format_utc(dt: datetime) -> str:
    """Format a timezone-aware datetime as canonical ISO-8601 UTC with trailing Z."""
    return _as_utc(dt, "dt").strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_zone(zone: str | None) -> ZoneInfo:
    if not isinstance(zone, str) or not zone:
        raise RuleScheduleError("Schedule rules require an IANA time zone.")
    try:
        return ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise RuleScheduleError(f"Unknown time zone '{zone}'.") from exc


def _expand_cron(expr: str, field_name: str) -> frozenset[int]:
    low, high = _CRON_BOUNDS[field_name]
    span = high - low + 1
    values: set[int] = set()
    for part in expr.split(","):
        if not part:
            raise RuleScheduleError(f"Invalid cron value in 'when.{field_name}'.")
        if "/" in part:
            if part.count("/") > 1:
                raise RuleScheduleError(f"Invalid cron step in 'when.{field_name}'.")
            base, step_text = part.split("/", 1)
            if not step_text.isdigit() or not (1 <= int(step_text) <= span):
                raise RuleScheduleError(f"Invalid cron step in 'when.{field_name}'.")
            step = int(step_text)
        else:
            base, step = part, 1
        if base == "*":
            values.update(range(low, high + 1, step))
        elif "-" in base:
            if base.count("-") > 1:
                raise RuleScheduleError(f"Invalid cron range in 'when.{field_name}'.")
            start_text, end_text = base.split("-", 1)
            if not (start_text.isdigit() and end_text.isdigit()):
                raise RuleScheduleError(f"Invalid cron range in 'when.{field_name}'.")
            start, end = int(start_text), int(end_text)
            if not (low <= start <= end <= high):
                raise RuleScheduleError(f"Cron range out of bounds in 'when.{field_name}'.")
            values.update(range(start, end + 1, step))
        elif base.isdigit() and low <= int(base) <= high:
            start = int(base)
            values.update(range(start, high + 1, step) if "/" in part else (start,))
        else:
            raise RuleScheduleError(f"Cron value out of bounds in 'when.{field_name}'.")
    return frozenset(values)


def _compile_schedule(when: RuleWhen) -> _SchedulePlan:
    if when.kind != "schedule":
        raise RuleScheduleError("Expected a schedule trigger.")
    if when.missed_policy not in MISSED_POLICIES:
        raise RuleScheduleError("Invalid missed_policy.")
    tz = _load_zone(when.zone)
    has_days_or_time = bool(when.days) or when.time is not None
    if has_days_or_time:
        if not when.days or when.time is None or TIME_RE.fullmatch(when.time) is None:
            raise RuleScheduleError("Schedule rules need valid days and HH:MM time.")
        try:
            day_indices = frozenset(WEEKDAYS.index(day) for day in when.days)
        except ValueError as exc:
            raise RuleScheduleError("Invalid weekday in schedule.") from exc
        hour, minute = (int(part) for part in when.time.split(":", 1))
        return _SchedulePlan(tz=tz, days=day_indices, times=((hour, minute),))
    if when.minute is None or when.hour is None:
        raise RuleScheduleError("Cron schedule rules need both minute and hour.")
    dom_expr = when.dom if when.dom is not None else "*"
    month_expr = when.month if when.month is not None else "*"
    dow_expr = when.dow if when.dow is not None else "*"
    minutes = sorted(_expand_cron(when.minute, "minute"))
    hours = sorted(_expand_cron(when.hour, "hour"))
    return _SchedulePlan(
        tz=tz,
        days=None,
        times=tuple((h, m) for h in hours for m in minutes),
        months=_expand_cron(month_expr, "month"),
        doms=_expand_cron(dom_expr, "dom"),
        dows=_expand_cron(dow_expr, "dow"),
        dom_star=dom_expr == "*",
        dow_star=dow_expr == "*",
    )


def resolve_wall_time(naive: datetime, tz: ZoneInfo) -> ScheduledSlot:
    """Resolve a naive local wall time in `tz`, handling gaps and fall-back folds (`fold=0`)."""
    if naive.tzinfo is not None:
        raise RuleScheduleError("Expected a naive local datetime.")
    dt0 = naive.replace(tzinfo=tz, fold=0)
    dt1 = naive.replace(tzinfo=tz, fold=1)
    utc0 = dt0.astimezone(UTC)
    utc1 = dt1.astimezone(UTC)
    rt0 = utc0.astimezone(tz).replace(tzinfo=None)
    rt1 = utc1.astimezone(tz).replace(tzinfo=None)
    if rt0 == naive and rt1 == naive:
        if utc0 != utc1:
            return ScheduledSlot(
                at=utc0,
                local=utc0.astimezone(tz),
                slot_key=format_utc(utc0),
                dst_kind="fold",
                dst_note=DST_FOLD_NOTE,
            )
        return ScheduledSlot(at=utc0, local=utc0.astimezone(tz), slot_key=format_utc(utc0))

    # Non-existent wall time in a spring-forward gap: find the first valid instant after the gap.
    lo = min(utc0, utc1).replace(microsecond=0)
    hi = max(utc0, utc1).replace(microsecond=0)
    steps = 0
    while lo.astimezone(tz).replace(tzinfo=None) >= naive and steps < _MAX_BRACKET_HOURS:
        lo -= timedelta(hours=1)
        steps += 1
    steps = 0
    while hi.astimezone(tz).replace(tzinfo=None) < naive and steps < _MAX_BRACKET_HOURS:
        hi += timedelta(hours=1)
        steps += 1
    if lo.astimezone(tz).replace(tzinfo=None) >= naive or hi.astimezone(tz).replace(tzinfo=None) < naive:
        at = max(utc0, utc1)
    else:
        span = int((hi - lo).total_seconds())
        while span > 1:
            mid = lo + timedelta(seconds=span // 2)
            if mid.astimezone(tz).replace(tzinfo=None) < naive:
                lo = mid
            else:
                hi = mid
            span = int((hi - lo).total_seconds())
        at = hi
    return ScheduledSlot(
        at=at,
        local=at.astimezone(tz),
        slot_key=format_utc(at),
        dst_kind="gap",
        dst_note=DST_GAP_NOTE,
    )


def _slots_for_date(plan: _SchedulePlan, day: date) -> list[ScheduledSlot]:
    by_utc: dict[datetime, ScheduledSlot] = {}
    for hour, minute in plan.times:
        slot = resolve_wall_time(datetime(day.year, day.month, day.day, hour, minute), plan.tz)
        existing = by_utc.get(slot.at)
        # Prefer an unshifted slot if a gap jump lands directly on another scheduled time.
        if existing is None or (existing.dst_kind is not None and slot.dst_kind is None):
            by_utc[slot.at] = slot
    return sorted(by_utc.values(), key=lambda item: item.at)


def _advance_month(day: date, direction: int) -> date:
    if direction > 0:
        return date(day.year + 1, 1, 1) if day.month == 12 else date(day.year, day.month + 1, 1)
    if day.month == 1:
        return date(day.year - 1, 12, 31)
    prev_month = day.month - 1
    return date(day.year, prev_month, calendar.monthrange(day.year, prev_month)[1])


def _next_slot_from_plan(plan: _SchedulePlan, after_utc: datetime) -> ScheduledSlot | None:
    if not plan.can_match():
        return None
    start_day = after_utc.astimezone(plan.tz).date() - timedelta(days=1)
    end_day = start_day + timedelta(days=366 * _MAX_SEARCH_YEARS)
    day = start_day
    best: ScheduledSlot | None = None
    best_day: date | None = None
    while day <= end_day:
        if best_day is not None and day > best_day + timedelta(days=1):
            break
        if plan.days is None and day.month not in plan.months:
            day = _advance_month(day, 1)
            continue
        if plan.matches_date(day):
            for slot in _slots_for_date(plan, day):
                if slot.at > after_utc and (best is None or slot.at < best.at):
                    best = slot
                    best_day = day
        day += timedelta(days=1)
    return best


def _previous_slot_from_plan(plan: _SchedulePlan, before_utc: datetime) -> ScheduledSlot | None:
    if not plan.can_match():
        return None
    start_day = before_utc.astimezone(plan.tz).date() + timedelta(days=1)
    end_day = start_day - timedelta(days=366 * _MAX_SEARCH_YEARS)
    day = start_day
    best: ScheduledSlot | None = None
    best_day: date | None = None
    while day >= end_day:
        if best_day is not None and day < best_day - timedelta(days=1):
            break
        if plan.days is None and day.month not in plan.months:
            day = _advance_month(day, -1)
            continue
        if plan.matches_date(day):
            for slot in reversed(_slots_for_date(plan, day)):
                if slot.at <= before_utc and (best is None or slot.at > best.at):
                    best = slot
                    best_day = day
        day -= timedelta(days=1)
    return best


def next_scheduled_slot(when: RuleWhen, *, after: datetime) -> ScheduledSlot | None:
    """Return the first scheduled slot strictly after `after`."""
    return _next_slot_from_plan(_compile_schedule(when), _as_utc(after, "after"))


def previous_scheduled_slot(when: RuleWhen, *, at_or_before: datetime) -> ScheduledSlot | None:
    """Return the latest scheduled slot at or before `at_or_before`."""
    return _previous_slot_from_plan(_compile_schedule(when), _as_utc(at_or_before, "at_or_before"))


def last_three_runs(when: RuleWhen, *, before: datetime | None = None) -> list[ScheduledSlot]:
    """Return up to the last three scheduled runs at or before `before`, oldest first."""
    plan = _compile_schedule(when)
    cursor = _as_utc(before, "before") if before is not None else datetime.now(UTC)
    found: list[ScheduledSlot] = []
    for _ in range(3):
        slot = _previous_slot_from_plan(plan, cursor)
        if slot is None:
            break
        found.append(slot)
        cursor = slot.at - timedelta(microseconds=1)
    found.reverse()
    return found


def detect_dst_note(
    when: RuleWhen,
    *,
    reference: datetime | None = None,
    recent_slots: Sequence[ScheduledSlot] | None = None,
) -> tuple[DstKind | None, str | None]:
    """Return DST gap/fold status if recent runs, the past day, or the next 374 days hit one."""
    if when.kind != "schedule":
        return None, None
    plan = _compile_schedule(when)
    if recent_slots:
        for slot in reversed(recent_slots):
            if slot.dst_kind is not None:
                return slot.dst_kind, slot.dst_note
    ref_utc = _as_utc(reference, "reference") if reference is not None else datetime.now(UTC)
    seen_dates: set[date] = set()
    candidate_dates: list[date] = []
    # Start one day back for same-day transitions and scan 375 days to cover the 371-day cycle.
    cursor = ref_utc.replace(minute=0, second=0, microsecond=0) - timedelta(days=1)
    prev_offset = cursor.astimezone(plan.tz).utcoffset()
    for _ in range(375 * 2):
        nxt = cursor + timedelta(hours=12)
        next_offset = nxt.astimezone(plan.tz).utcoffset()
        if next_offset != prev_offset:
            d0 = cursor.astimezone(plan.tz).date()
            d1 = nxt.astimezone(plan.tz).date()
            for offset in (-1, 0, 1):
                for base in (d0, d1):
                    day = base + timedelta(days=offset)
                    if day not in seen_dates:
                        seen_dates.add(day)
                        candidate_dates.append(day)
        cursor = nxt
        prev_offset = next_offset
    for day in sorted(candidate_dates):
        if plan.matches_date(day):
            for slot in _slots_for_date(plan, day):
                if slot.dst_kind is not None:
                    return slot.dst_kind, slot.dst_note
    return None, None


def _count_slots(
    plan: _SchedulePlan, first: ScheduledSlot, last: ScheduledSlot, limit: int
) -> tuple[int, bool]:
    if first.at == last.at:
        return 1, False
    start_day = first.at.astimezone(plan.tz).date() - timedelta(days=1)
    end_day = last.at.astimezone(plan.tz).date() + timedelta(days=1)
    day = start_day
    seen: set[datetime] = set()
    while day <= end_day:
        if plan.days is None and day.month not in plan.months:
            day = _advance_month(day, 1)
            continue
        if plan.matches_date(day):
            for slot in _slots_for_date(plan, day):
                if first.at <= slot.at <= last.at and slot.at not in seen:
                    if len(seen) == limit:
                        return limit, True
                    seen.add(slot.at)
        day += timedelta(days=1)
    return len(seen), False


def evaluate_schedule(
    when: RuleWhen,
    *,
    next_due_at: datetime | None,
    now: datetime,
    grace_seconds: int = DEFAULT_GRACE_SECONDS,
    max_counted_missed: int = MAX_COUNTED_MISSED,
) -> DueDecision:
    """Decide whether to wait, run, or skip based on `next_due_at`, `now`, and `missed_policy`."""
    if grace_seconds < 0:
        raise RuleScheduleError("Field 'grace_seconds' cannot be negative.")
    if max_counted_missed < 1:
        raise RuleScheduleError("Field 'max_counted_missed' must be at least 1.")
    plan = _compile_schedule(when)
    now_utc = _as_utc(now, "now")
    if next_due_at is None:
        return DueDecision(
            action="wait",
            run_slot=None,
            next_due_at=_next_slot_from_plan(plan, now_utc),
        )
    due_utc = _as_utc(next_due_at, "next_due_at")
    if now_utc < due_utc:
        first = _next_slot_from_plan(plan, due_utc - timedelta(microseconds=1))
        return DueDecision(action="wait", run_slot=None, next_due_at=first)

    first = _next_slot_from_plan(plan, due_utc - timedelta(microseconds=1))
    if first is None or first.at > now_utc:
        return DueDecision(action="wait", run_slot=None, next_due_at=first)

    upcoming = _next_slot_from_plan(plan, now_utc)
    latest = _previous_slot_from_plan(plan, now_utc)
    if latest is None or latest.at < first.at:
        return DueDecision(action="wait", run_slot=None, next_due_at=upcoming)

    latest_on_time = (now_utc - latest.at).total_seconds() <= grace_seconds
    # Count one extra slot when latest is on time so max_counted_missed caps only missed slots.
    count_limit = max_counted_missed + (1 if latest_on_time else 0)
    total, truncated = _count_slots(plan, first, latest, count_limit)
    if total == 1 and latest_on_time:
        return DueDecision(action="run", run_slot=latest, next_due_at=upcoming)

    missed_before_latest = total - 1 if latest_on_time else total
    if when.missed_policy == "skip":
        if latest_on_time:
            return DueDecision(
                action="run",
                run_slot=latest,
                next_due_at=upcoming,
                missed_count=missed_before_latest,
                missed_truncated=truncated,
                log_quiet=True,
                note=MISSED_SKIPPED_NOTE,
            )
        return DueDecision(
            action="skip",
            run_slot=None,
            next_due_at=upcoming,
            missed_count=missed_before_latest,
            missed_truncated=truncated,
            log_quiet=True,
            note=MISSED_SKIPPED_NOTE,
        )
    return DueDecision(
        action="run",
        run_slot=latest,
        next_due_at=upcoming,
        missed_count=missed_before_latest,
        missed_truncated=truncated,
        log_quiet=False,
        note=MISSED_ONCE_NOTE,
    )


# ------------------------------------------------------------------ deterministic sentence parser


def _normalize_sentence(raw: str) -> str:
    if not isinstance(raw, str):
        raise RuleScheduleError("Rule sentence must be text.")
    if len(raw) > MAX_SENTENCE_LEN:
        raise RuleScheduleError(f"Rule sentence exceeds {MAX_SENTENCE_LEN} characters.")
    if _CONTROL_RE.search(raw) is not None:
        raise RuleScheduleError("Rule sentence contains control characters.")
    if has_secret(raw):
        raise RuleSecretError("Rule sentence appears to contain a secret value.")
    cleaned = raw.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    cleaned = " ".join(cleaned.split()).strip().rstrip(".")
    # Re-check after normalizing curly quotes because hiding.has_secret only matches ASCII quotes.
    if has_secret(cleaned):
        raise RuleSecretError("Rule sentence appears to contain a secret value.")
    if not cleaned:
        raise RuleScheduleError("Rule sentence cannot be empty.")
    return cleaned


def _resolve_zone(raw_zone: str | None, default_zone: str) -> str | None:
    if not raw_zone:
        return default_zone
    candidate = "UTC" if raw_zone.upper() in ("UTC", "GMT") else raw_zone
    try:
        ZoneInfo(candidate)
        return candidate
    except (ZoneInfoNotFoundError, ValueError):
        return None


def _parse_days(spec: str) -> tuple[str, ...] | None:
    lower = spec.lower().strip()
    if lower in ("day", "days", "daily", "morning", "mornings", "evening", "evenings", "night", "nights", "nightly"):
        return WEEKDAYS
    if lower in ("weekday", "weekdays", "business day", "business days"):
        return ("mon", "tue", "wed", "thu", "fri")
    if lower in ("weekend", "weekends"):
        return ("sat", "sun")
    days: set[str] = set()
    for start_name, end_name in _DAY_RANGE_RE.findall(lower):
        start_idx = WEEKDAYS.index(_DAY_NAMES[start_name.lower()])
        end_idx = WEEKDAYS.index(_DAY_NAMES[end_name.lower()])
        idx = start_idx
        while True:
            days.add(WEEKDAYS[idx])
            if idx == end_idx:
                break
            idx = (idx + 1) % 7
    stripped = _DAY_RANGE_RE.sub(" ", lower)
    for token in _DAY_TOKEN_RE.findall(stripped):
        days.add(_DAY_NAMES[token.lower()])
    if not days:
        return None
    return tuple(sorted(days, key=WEEKDAYS.index))


def _parse_time_parts(
    hour_text: str | None,
    minute_text: str | None,
    ampm: str | None,
    daypart: str | None,
    night: str | None,
    *,
    raw_matched: str,
    day_word: str = "",
) -> str | None:
    lowered = raw_matched.lower()
    if "midnight" in lowered:
        return "00:00"
    if "noon" in lowered:
        return "12:00"
    if hour_text is None:
        return None
    hour = int(hour_text)
    minute = int(minute_text) if minute_text is not None else 0
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    if ampm:
        meridiem = ampm.lower().replace(".", "")
        if not (1 <= hour <= 12):
            return None
        if meridiem == "am":
            hour = 0 if hour == 12 else hour
        else:
            hour = 12 if hour == 12 else hour + 12
    else:
        period = (daypart or night or day_word).lower()
        if period in ("afternoon", "evening", "evenings", "night", "nights", "nightly") and 1 <= hour <= 11:
            hour += 12
        elif period in ("morning", "mornings", "night", "nights", "nightly") and hour == 12:
            hour = 0
    return f"{hour:02d}:{minute:02d}"


def _default_time_for(day_word: str) -> str:
    lower = day_word.lower().strip()
    if lower in ("morning", "mornings"):
        return "08:00"
    if lower in ("evening", "evenings"):
        return "18:00"
    if lower in ("night", "nights", "nightly"):
        return "22:00"
    return DEFAULT_WEEKLY_TIME


def _extract_sleep_policy(text: str) -> tuple[str, str]:
    policy = "once"
    if _SLEEP_SKIP_RE.search(text):
        policy = "skip"
        text = _SLEEP_SKIP_RE.sub(" ", text)
    elif _SLEEP_ONCE_RE.search(text):
        policy = "once"
        text = _SLEEP_ONCE_RE.sub(" ", text)
    text = re.sub(r"\s*,\s*,\s*", ", ", text)
    text = re.sub(r"\s+", " ", text).strip(" ,;")
    return policy, text


def _days_to_dow(days: tuple[str, ...]) -> str:
    if days == WEEKDAYS:
        return "*"
    if days == ("mon", "tue", "wed", "thu", "fri"):
        return "1-5"
    if days == ("sat", "sun"):
        return "0,6"
    indices = sorted((WEEKDAYS.index(day) + 1) % 7 for day in days)
    return ",".join(str(idx) for idx in indices)


def _consume_zone_prefix(task: str, default_zone: str) -> tuple[str, str]:
    match = _ZONE_PREFIX_RE.match(task)
    if match is None:
        return default_zone, task
    resolved = _resolve_zone(match.group(1), default_zone)
    if resolved is None:
        return default_zone, task
    return resolved, task[match.end() :].strip(" ,;:")


def _consume_zone_suffix(text: str, default_zone: str) -> tuple[str, str]:
    match = _ZONE_SUFFIX_RE.search(text)
    if match is None:
        return default_zone, text
    resolved = _resolve_zone(match.group(1), default_zone)
    if resolved is None:
        return default_zone, text
    return resolved, text[: match.start()].strip(" ,;:")


def _match_interval(match: re.Match[str], zone: str, policy: str) -> RuleWhen | None:
    count_text, unit_text, phrase_text, days_text = match.groups()
    dow = "*"
    if days_text:
        parsed_days = _parse_days(days_text)
        if parsed_days is None:
            return None
        dow = _days_to_dow(parsed_days)
    if phrase_text:
        phrase = " ".join(phrase_text.lower().split())
        if phrase == "every minute":
            return RuleWhen(kind="schedule", minute="*", hour="*", dom="*", month="*", dow=dow, zone=zone, missed_policy=policy)
        return RuleWhen(kind="schedule", minute="0", hour="*", dom="*", month="*", dow=dow, zone=zone, missed_policy=policy)
    count = int(count_text)
    unit = unit_text.lower()
    if unit.startswith("min"):
        if not (1 <= count <= 59):
            return None
        minute_expr = "*" if count == 1 else f"*/{count}"
        return RuleWhen(kind="schedule", minute=minute_expr, hour="*", dom="*", month="*", dow=dow, zone=zone, missed_policy=policy)
    if not (1 <= count <= 23):
        return None
    hour_expr = "*" if count == 1 else f"*/{count}"
    return RuleWhen(kind="schedule", minute="0", hour=hour_expr, dom="*", month="*", dow=dow, zone=zone, missed_policy=policy)


def _match_day_schedule(
    match: re.Match[str], zone: str, policy: str, task: str
) -> tuple[RuleWhen, str | None] | None:
    prefix, day_word, hour_text, minute_text, ampm, daypart, night = match.groups()
    if prefix is None and day_word.lower().strip() in _BARE_AMBIGUOUS_DAYS:
        return None
    if _BAD_TIME_TAIL_RE.match(task):
        return None
    days = _parse_days(day_word)
    if days is None:
        return None
    note: str | None = None
    time_slice = match.group(0)
    time_value = _parse_time_parts(
        hour_text,
        minute_text,
        ampm,
        daypart,
        night,
        raw_matched=time_slice,
        day_word=day_word,
    )
    if time_value is None:
        # Reject invalid explicit clock times such as "at 25:00" or "at 13 pm".
        if re.search(r"\bat\s+\d", time_slice, re.IGNORECASE):
            return None
        time_value = _default_time_for(day_word)
        if day_word.lower() not in ("morning", "mornings", "evening", "evenings", "night", "nights", "nightly"):
            note = DEFAULT_TIME_NOTE
    return RuleWhen(kind="schedule", days=days, time=time_value, zone=zone, missed_policy=policy), note


def _with_zone(when: RuleWhen, zone: str) -> RuleWhen:
    if when.zone == zone:
        return when
    return RuleWhen(
        kind="schedule",
        days=when.days,
        time=when.time,
        minute=when.minute,
        hour=when.hour,
        dom=when.dom,
        month=when.month,
        dow=when.dow,
        zone=zone,
        missed_policy=when.missed_policy,
    )


def _extract_schedule(text: str, default_zone: str, policy: str) -> tuple[RuleWhen, str, str | None] | None:
    if match := _LEAD_INTERVAL_RE.search(text):
        task = text[match.end() :].strip(" ,;:")
        zone, task = _consume_zone_prefix(task, default_zone)
        when = _match_interval(match, zone, policy)
        if when is not None:
            return when, task, None

    trail_zone, without_trail_zone = _consume_zone_suffix(text, default_zone)
    if match := _TRAIL_INTERVAL_RE.search(without_trail_zone):
        when = _match_interval(match, trail_zone, policy)
        if when is not None:
            return when, without_trail_zone[: match.start()].strip(" ,;:"), None

    if match := _LEAD_MONTHLY_RE.search(text):
        task = text[match.end() :].strip(" ,;:")
        if _BAD_TIME_TAIL_RE.match(task):
            return None
        dom = int(match.group(1) or match.group(2))
        zone, task = _consume_zone_prefix(task, default_zone)
        if 1 <= dom <= 31:
            raw_time = _parse_time_parts(
                match.group(3), match.group(4), match.group(5), match.group(6), match.group(7),
                raw_matched=match.group(0),
            )
            note = None
            if raw_time is None:
                if re.search(r"\bat\s+\d", match.group(0), re.IGNORECASE):
                    return None
                raw_time = DEFAULT_WEEKLY_TIME
                note = DEFAULT_TIME_NOTE
            hour, minute = (int(part) for part in raw_time.split(":", 1))
            when = RuleWhen(
                kind="schedule",
                minute=str(minute),
                hour=str(hour),
                dom=str(dom),
                month="*",
                dow="*",
                zone=zone,
                missed_policy=policy,
            )
            return when, task, note

    if match := _LEAD_WEEKLY_RE.search(text):
        task = text[match.end() :].strip(" ,;:")
        if _BAD_TIME_TAIL_RE.match(task):
            return None
        days = _parse_days(match.group(1)) if match.group(1) else ("mon",)
        zone, task = _consume_zone_prefix(task, default_zone)
        if days is not None:
            raw_time = _parse_time_parts(
                match.group(2), match.group(3), match.group(4), match.group(5), match.group(6),
                raw_matched=match.group(0),
            )
            note = None
            if raw_time is None:
                if re.search(r"\bat\s+\d", match.group(0), re.IGNORECASE):
                    return None
                raw_time = DEFAULT_WEEKLY_TIME
                note = DEFAULT_TIME_NOTE
            when = RuleWhen(kind="schedule", days=days, time=raw_time, zone=zone, missed_policy=policy)
            return when, task, note

    if match := _LEAD_SCHEDULE_RE.search(text):
        task = text[match.end() :].strip(" ,;:")
        parsed = _match_day_schedule(match, default_zone, policy, task)
        if parsed is not None:
            when, note = parsed
            zone, task = _consume_zone_prefix(task, default_zone)
            return _with_zone(when, zone), task, note

    if match := _TRAIL_SCHEDULE_RE.search(without_trail_zone):
        parsed = _match_day_schedule(match, trail_zone, policy, "")
        if parsed is not None:
            when, note = parsed
            return when, without_trail_zone[: match.start()].strip(" ,;:"), note
    return None


def _extract_branch(clause: str) -> str | None:
    match = _BRANCH_RE.search(clause)
    if match is None:
        return None
    branch = match.group(1).rstrip(".,;:")
    if branch.lower() in ("a", "an", "the", "pr", "pull", "github", "this", "my"):
        return None
    if ".." in branch or _SAFE_BRANCH_RE.fullmatch(branch) is None:
        return None
    return branch


def _extract_labels(clause: str) -> tuple[str, ...]:
    match = _LABELS_RE.search(clause)
    if match is None:
        return ()
    body = match.group(1).strip()
    quoted = [item[0] or item[1] for item in _QUOTED_RE.findall(body)]
    if quoted:
        return tuple(sorted(set(label.strip() for label in quoted if label.strip()))[:MAX_LABELS])
    body = re.split(r"\s+(?:by|from|every|on|for)\b", body, maxsplit=1, flags=re.IGNORECASE)[0].strip()
    parts = re.split(r"\s*,\s*(?:or|and)\s+|\s+(?:or|and)\s+|\s*,\s*", body, flags=re.IGNORECASE)
    labels: list[str] = []
    for part in parts:
        token = part.strip(" .,;:")
        if not token or " " in token or len(token) > 64:
            if labels:
                break
            continue
        labels.append(token)
    return tuple(sorted(set(labels))[:MAX_LABELS])


def _extract_agent(text: str) -> str | None:
    for agent_id, pattern in _AGENT_PATTERNS:
        if pattern.search(text):
            return agent_id
    return None


def _split_event_clause(text: str) -> tuple[str, str] | None:
    match = _OXFORD_LABELED_CLAUSE_RE.match(text)
    if match is None:
        match = re.match(r"^(?:when|whenever|on)\s+(.+?)(?:\s*[,;:]\s*|\s+then\s+|$)(.*)$", text, re.IGNORECASE)
    if match is None:
        return None
    return match.group(1).strip(), match.group(2).strip(" ,;:")


def _extract_poll_interval(clause: str) -> int:
    match = re.search(r"\bevery\s+(\d+)\s*(second|seconds|sec|secs|minute|minutes|min|mins|hour|hours|hr|hrs)\b", clause, re.IGNORECASE)
    if match is None:
        return DEFAULT_GITHUB_INTERVAL
    value = int(match.group(1))
    unit = match.group(2).lower()
    if unit.startswith("min"):
        seconds = value * 60
    elif unit.startswith("h"):
        seconds = value * 3600
    else:
        seconds = value
    low, high = GITHUB_INTERVAL_RANGE
    return max(low, min(high, seconds))


def _extract_event(text: str) -> tuple[RuleWhen, str] | None:
    split = _split_event_clause(text)
    if split is None:
        return None
    clause, task = split
    lower = clause.lower()
    interval = _extract_poll_interval(clause)
    author_filter = "any"
    if re.search(r"\b(?:by|from)\s+(?:a\s+|any\s+)?collaborators?\b", lower):
        author_filter = "collaborator"
    elif re.search(r"\b(?:by|from)\s+(?:me|myself|self)\b", lower):
        author_filter = "self"

    if re.search(r"\b(?:web\s+message|webhook)\b", lower):
        scheme = "github" if "github" in lower else "hmac_v1"
        return RuleWhen(kind="webhook", scheme=scheme), task

    if re.search(r"\blimit\s+resets?\b|\bresets?\s+(?:its\s+)?limit\b|\busage\s+resets?\b", lower):
        return RuleWhen(kind="local", event="limit_reset", agent=_extract_agent(clause)), task

    if re.search(r"\b(?:pr|pull\s+request)\b.*\bchecks?\s+fail(?:s|ed)?\b|\bchecks?\s+fail(?:s|ed)?\s+on\s+(?:a\s+|any\s+)?(?:pr|pull\s+request)\b", lower):
        return (
            RuleWhen(
                kind="github",
                event="pr_check_failed",
                interval_seconds=interval,
                labels=_extract_labels(clause),
                author_filter=author_filter,
                branch=_extract_branch(clause),
            ),
            task,
        )

    if re.search(r"\bchecks?\s+fail(?:s|ed)?\b|\btests?\s+fail(?:s|ed)?\b|\bci\s+fail(?:s|ed)?\b", lower):
        return RuleWhen(kind="local", event="check_failed", branch=_extract_branch(clause)), task

    if re.search(r"\bbranch\s+(?:is\s+|gets?\s+)?merged?\b|\bmerged?\s+into\b|\bbranch\s+merge\b", lower):
        return RuleWhen(kind="local", event="branch_merged", branch=_extract_branch(clause)), task

    if re.search(r"\bissues?\b.*\blabeled\b", lower):
        return (
            RuleWhen(
                kind="github",
                event="issue_labeled",
                interval_seconds=interval,
                labels=_extract_labels(clause),
                author_filter=author_filter,
            ),
            task,
        )

    if re.search(r"\bissues?\b.*\b(?:open(?:s|ed)?|created)\b|\bnew\s+issues?\b", lower):
        return (
            RuleWhen(
                kind="github",
                event="issue_opened",
                interval_seconds=interval,
                labels=_extract_labels(clause),
                author_filter=author_filter,
            ),
            task,
        )

    if re.search(r"\bissues?\b.*\b(?:updat(?:e|es|ed)|chang(?:e|es|ed))\b", lower):
        return (
            RuleWhen(
                kind="github",
                event="issue_updated",
                interval_seconds=interval,
                labels=_extract_labels(clause),
                author_filter=author_filter,
            ),
            task,
        )

    if re.search(r"\b(?:pr|pull\s+request)\b.*\b(?:open(?:s|ed)?|created)\b|\bnew\s+(?:pr|pull\s+request)\b", lower):
        return (
            RuleWhen(
                kind="github",
                event="pr_opened",
                interval_seconds=interval,
                labels=_extract_labels(clause),
                author_filter=author_filter,
                branch=_extract_branch(clause),
            ),
            task,
        )

    if re.search(r"\b(?:pr|pull\s+request)\b.*\b(?:updat(?:e|es|ed)|chang(?:e|es|ed))\b", lower):
        return (
            RuleWhen(
                kind="github",
                event="pr_updated",
                interval_seconds=interval,
                labels=_extract_labels(clause),
                author_filter=author_filter,
                branch=_extract_branch(clause),
            ),
            task,
        )
    return None


def _extract_commands(text: str) -> tuple[str, ...]:
    found: list[str] = []
    for command, pattern in _COMMAND_PATTERNS:
        if pattern.search(text) and command not in found:
            found.append(command)
    return tuple(found)


def _derive_name(task: str) -> str:
    clean = " ".join(task.split()).strip(" ,;:.")
    if not clean:
        return "New rule"
    titled = clean[0].upper() + clean[1:]
    if len(titled) > _MAX_NAME_LEN:
        head = re.split(r",\s+|\s+and\s+", titled, maxsplit=1)[0]
        if 10 <= len(head) <= _MAX_NAME_LEN:
            return head.rstrip(" ,;:.")
        cut = titled[: _MAX_NAME_LEN - 1]
        trimmed = cut.rsplit(None, 1)[0] if " " in cut else cut
        return trimmed.rstrip(" ,;:.") + "…"
    return titled


def _slugify(name: str) -> str:
    ascii_only = name.encode("ascii", "ignore").decode("ascii").lower()
    slug = _NON_SLUG_RE.sub("-", ascii_only).strip("-")[:_MAX_SLUG_LEN].strip("-")
    return slug or "rule"


def _build_steps(task: str, mode: str, commands: tuple[str, ...]) -> tuple[RuleStep, ...]:
    prompt_text = task.strip()
    if not prompt_text:
        prompt_text = "Run the rule."
    else:
        prompt_text = prompt_text[0].upper() + prompt_text[1:]
        if prompt_text[-1] not in ".!?":
            prompt_text += "."

    steps: list[RuleStep] = []
    pure_match = _PURE_CHECK_RE.fullmatch(task.strip(" ."))
    if mode == "ask":
        steps.append(RuleStep(id="answer", kind="agent", effect="read_only", prompt=prompt_text))
    elif pure_match is not None and len(commands) == 1 and pure_match.group(1).strip().lower() == commands[0].lower():
        steps.append(RuleStep(id="run_checks", kind="command", effect="read_only", command=commands[0]))
    else:
        effect = "local_copy" if mode == "agent" else "read_only"
        steps.append(RuleStep(id="run_task", kind="agent", effect=effect, prompt=prompt_text))

    for action, pattern in _GATE_PATTERNS:
        if pattern.search(task):
            steps.append(RuleStep(id=f"approve_{action}", kind="gate", effect="external_once", action=action))

    if _NOTIFY_RE.search(task):
        steps.append(RuleStep(id="notify_summary", kind="notify", effect="read_only", when="on_change"))
    return tuple(steps)


def parse_sentence(
    sentence: str,
    *,
    zone: str = "UTC",
    project_path: str | None = None,
    now: datetime | None = None,
) -> RulePreview:
    """Deterministically parse a plain rule sentence into editable parts and preview runs."""
    _load_zone(zone)
    normalized = _normalize_sentence(sentence)
    ref_utc = _as_utc(now, "now") if now is not None else datetime.now(UTC)
    policy, cleaned = _extract_sleep_policy(normalized)

    when: RuleWhen | None = None
    task = cleaned
    parse_note: str | None = None

    if event_match := _extract_event(cleaned):
        when, task = event_match
    elif schedule_match := _extract_schedule(cleaned, zone, policy):
        when, task, parse_note = schedule_match

    # Fall back to the full sentence when the trigger occupied the whole input.
    effective_task = task or cleaned
    agent = _extract_agent(effective_task) or "local"
    session_policy = "same" if _SAME_SESSION_RE.search(cleaned) else "new"
    if _READ_ONLY_RE.search(cleaned):
        mode = "ask"
    elif _PLAN_ONLY_RE.search(cleaned):
        mode = "plan"
    else:
        mode = "agent"

    commands = _extract_commands(effective_task)
    where = RuleWhere(project_rel=".", session=session_policy, copy=True)
    who = RuleWho(agent=agent, model="default", effort="medium")
    may_do = RuleMayDo(mode=mode, commands=commands, paths=())
    stop = RuleStop(
        max_minutes=DEFAULT_MAX_MINUTES,
        max_tokens=DEFAULT_MAX_TOKENS,
        max_runs_per_day=DEFAULT_MAX_RUNS_PER_DAY,
        max_consecutive_failures=DEFAULT_MAX_CONSECUTIVE_FAILURES,
    )
    name = _derive_name(effective_task)
    slug = _slugify(name)
    steps = _build_steps(effective_task, mode, commands)

    where_dict = where.to_dict()
    if project_path is not None:
        where_dict["project_path"] = project_path

    if when is None:
        parts: dict[str, Any] = {
            "id": slug,
            "name": name,
            "sentence": sentence.strip(),
            "when": None,
            "where": where_dict,
            "who": who.to_dict(),
            "may_do": may_do.to_dict(),
            "stop": stop.to_dict(),
            "steps": [step.to_dict() for step in steps],
        }
        return RulePreview(
            recognized=False,
            spec=None,
            parts=parts,
            last_three_runs=(),
            dst_kind=None,
            dst_note=None,
            parse_note=UNRECOGNIZED_SCHEDULE_NOTE,
            source="parser",
        )

    spec = validate_rule(
        RuleSpec(
            schema=SCHEMA_VERSION,
            id=slug,
            name=name,
            sentence=sentence.strip(),
            when=when,
            where=where,
            who=who,
            may_do=may_do,
            stop=stop,
            steps=steps,
        )
    )
    recent_slots = last_three_runs(spec.when, before=ref_utc) if spec.when.kind == "schedule" else []
    dst_kind, dst_note = detect_dst_note(spec.when, reference=ref_utc, recent_slots=recent_slots)
    parts = spec.to_dict()
    parts["where"] = where_dict
    return RulePreview(
        recognized=True,
        spec=spec,
        parts=parts,
        last_three_runs=tuple(slot.slot_key for slot in recent_slots),
        dst_kind=dst_kind,
        dst_note=dst_note,
        parse_note=parse_note,
        source="parser",
    )
