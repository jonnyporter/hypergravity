"""Tests for rule schedule math, DST transitions, sleep policy, and sentence parsing."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

from hypergravity_server.rules_file import RuleSecretError, RuleWhen, format_rule_toml
from hypergravity_server.rules_schedule import (
    DEFAULT_TIME_NOTE,
    DST_FOLD_NOTE,
    DST_GAP_NOTE,
    MISSED_ONCE_NOTE,
    MISSED_SKIPPED_NOTE,
    UNRECOGNIZED_SCHEDULE_NOTE,
    RuleScheduleError,
    detect_dst_note,
    evaluate_schedule,
    format_utc,
    last_three_runs,
    next_scheduled_slot,
    parse_sentence,
    previous_scheduled_slot,
    resolve_wall_time,
)

DENVER = ZoneInfo("America/Denver")
NEW_YORK = ZoneInfo("America/New_York")
LORD_HOWE = ZoneInfo("Australia/Lord_Howe")
FAKE_STRIPE = "sk_live_51HabcDEF123"


def _daily(time_str: str, zone: str = "America/Denver", *, policy: str = "once") -> RuleWhen:
    return RuleWhen(
        kind="schedule",
        days=("mon", "tue", "wed", "thu", "fri", "sat", "sun"),
        time=time_str,
        zone=zone,
        missed_policy=policy,
    )


def _weekdays(time_str: str, zone: str = "America/Denver", *, policy: str = "once") -> RuleWhen:
    return RuleWhen(
        kind="schedule",
        days=("mon", "tue", "wed", "thu", "fri"),
        time=time_str,
        zone=zone,
        missed_policy=policy,
    )


def test_spring_forward_gap_resolves_to_first_valid_time() -> None:
    # America/Denver jumps from 01:59:59 MST (-07:00) to 03:00:00 MDT (-06:00) on 2026-03-08.
    slot = resolve_wall_time(datetime(2026, 3, 8, 2, 30), DENVER)
    assert slot.slot_key == "2026-03-08T09:00:00Z"
    assert (slot.local.hour, slot.local.minute) == (3, 0)
    assert slot.dst_kind == "gap"
    assert slot.dst_note == DST_GAP_NOTE

    ny_slot = resolve_wall_time(datetime(2026, 3, 8, 2, 30), NEW_YORK)
    assert ny_slot.slot_key == "2026-03-08T07:00:00Z"
    assert (ny_slot.local.hour, ny_slot.local.minute) == (3, 0)
    assert ny_slot.dst_kind == "gap"

    # Australia/Lord_Howe shifts by 30 minutes (02:00 -> 02:30) on 2026-10-04.
    lh_slot = resolve_wall_time(datetime(2026, 10, 4, 2, 15), LORD_HOWE)
    assert lh_slot.slot_key == "2026-10-03T15:30:00Z"
    assert (lh_slot.local.hour, lh_slot.local.minute) == (2, 30)
    assert lh_slot.dst_kind == "gap"

    when = _daily("02:30")
    nxt = next_scheduled_slot(when, after=datetime(2026, 3, 8, 8, 45, tzinfo=UTC))
    assert nxt is not None and nxt.slot_key == "2026-03-08T09:00:00Z"
    assert nxt.dst_kind == "gap"

    after_gap = next_scheduled_slot(when, after=datetime(2026, 3, 8, 9, 0, tzinfo=UTC))
    assert after_gap is not None and after_gap.slot_key == "2026-03-09T08:30:00Z"
    assert after_gap.dst_kind is None

    recent = last_three_runs(when, before=datetime(2026, 3, 9, 10, 0, tzinfo=UTC))
    assert [s.slot_key for s in recent] == [
        "2026-03-07T09:30:00Z",
        "2026-03-08T09:00:00Z",
        "2026-03-09T08:30:00Z",
    ]
    assert [s.dst_kind for s in recent] == [None, "gap", None]


def test_fall_back_fold_runs_once_at_fold_zero() -> None:
    # America/Denver repeats 01:00..01:59 on 2026-11-01; fold=0 is MDT (-06:00) at 07:30Z.
    slot = resolve_wall_time(datetime(2026, 11, 1, 1, 30), DENVER)
    assert slot.slot_key == "2026-11-01T07:30:00Z"
    assert slot.local.fold == 0
    assert slot.dst_kind == "fold"
    assert slot.dst_note == DST_FOLD_NOTE

    when = _daily("01:30")
    before_fold = next_scheduled_slot(when, after=datetime(2026, 11, 1, 7, 0, tzinfo=UTC))
    assert before_fold is not None and before_fold.slot_key == "2026-11-01T07:30:00Z"

    # Between fold=0 (07:30Z) and fold=1 (08:30Z), the next run is the next day, not fold=1.
    between = next_scheduled_slot(when, after=datetime(2026, 11, 1, 8, 0, tzinfo=UTC))
    assert between is not None and between.slot_key == "2026-11-02T08:30:00Z"
    assert between.dst_kind is None

    prev = previous_scheduled_slot(when, at_or_before=datetime(2026, 11, 1, 8, 45, tzinfo=UTC))
    assert prev is not None and prev.slot_key == "2026-11-01T07:30:00Z"
    assert prev.dst_kind == "fold"

    recent = last_three_runs(when, before=datetime(2026, 11, 2, 9, 0, tzinfo=UTC))
    assert [s.slot_key for s in recent] == [
        "2026-10-31T07:30:00Z",
        "2026-11-01T07:30:00Z",
        "2026-11-02T08:30:00Z",
    ]


def test_cron_gap_deduplication_and_impossible_date() -> None:
    cron_gap = RuleWhen(kind="schedule", minute="0,30", hour="2", dom="*", month="*", dow="*", zone="America/Denver")
    nxt = next_scheduled_slot(cron_gap, after=datetime(2026, 3, 8, 8, 0, tzinfo=UTC))
    assert nxt is not None and nxt.slot_key == "2026-03-08T09:00:00Z"
    after_nxt = next_scheduled_slot(cron_gap, after=nxt.at)
    assert after_nxt is not None and after_nxt.slot_key == "2026-03-09T08:00:00Z"

    cron_valid = RuleWhen(kind="schedule", minute="0,30", hour="2,3", dom="*", month="*", dow="*", zone="America/Denver")
    coincides = next_scheduled_slot(cron_valid, after=datetime(2026, 3, 8, 8, 0, tzinfo=UTC))
    assert coincides is not None and coincides.slot_key == "2026-03-08T09:00:00Z"
    assert coincides.dst_kind is None

    # Cron ORs dom and dow when both are restricted.
    cron_or = RuleWhen(kind="schedule", minute="0", hour="9", dom="15", month="*", dow="1", zone="UTC")
    first = next_scheduled_slot(cron_or, after=datetime(2026, 12, 13, 12, 0, tzinfo=UTC))
    second = next_scheduled_slot(cron_or, after=first.at) if first else None
    assert first is not None and first.slot_key == "2026-12-14T09:00:00Z"  # Monday
    assert second is not None and second.slot_key == "2026-12-15T09:00:00Z"  # 15th

    impossible = RuleWhen(kind="schedule", minute="0", hour="9", dom="31", month="2", dow="*", zone="UTC")
    assert next_scheduled_slot(impossible, after=datetime(2026, 1, 1, 0, 0, tzinfo=UTC)) is None


def test_sleep_once_and_skip_policies() -> None:
    due = datetime(2026, 12, 23, 15, 0, tzinfo=UTC)
    woke_late = datetime(2026, 12, 25, 17, 0, tzinfo=UTC)

    once_decision = evaluate_schedule(_weekdays("08:00", policy="once"), next_due_at=due, now=woke_late)
    assert once_decision.action == "run"
    assert once_decision.run_slot is not None and once_decision.run_slot.slot_key == "2026-12-25T15:00:00Z"
    assert once_decision.next_due_at is not None and once_decision.next_due_at.slot_key == "2026-12-28T15:00:00Z"
    assert once_decision.missed_count == 3
    assert once_decision.log_quiet is False
    assert once_decision.note == MISSED_ONCE_NOTE

    skip_decision = evaluate_schedule(_weekdays("08:00", policy="skip"), next_due_at=due, now=woke_late)
    assert skip_decision.action == "skip"
    assert skip_decision.run_slot is None
    assert skip_decision.next_due_at is not None and skip_decision.next_due_at.slot_key == "2026-12-28T15:00:00Z"
    assert skip_decision.missed_count == 3
    assert skip_decision.log_quiet is True
    assert skip_decision.note == MISSED_SKIPPED_NOTE

    # Normal polling jitter within grace runs even under skip policy.
    on_time = evaluate_schedule(
        _weekdays("08:00", policy="skip"),
        next_due_at=due,
        now=datetime(2026, 12, 23, 15, 0, 25, tzinfo=UTC),
    )
    assert on_time.action == "run"
    assert on_time.missed_count == 0
    assert on_time.note is None
    assert on_time.log_quiet is False

    # Waking right on time for Dec 25 after missing Dec 23 and Dec 24 skips the earlier two and runs Dec 25.
    skip_then_due = evaluate_schedule(
        _weekdays("08:00", policy="skip"),
        next_due_at=due,
        now=datetime(2026, 12, 25, 15, 0, 15, tzinfo=UTC),
    )
    assert skip_then_due.action == "run"
    assert skip_then_due.run_slot is not None and skip_then_due.run_slot.slot_key == "2026-12-25T15:00:00Z"
    assert skip_then_due.missed_count == 2
    assert skip_then_due.log_quiet is True
    assert skip_then_due.note == MISSED_SKIPPED_NOTE

    seeded = evaluate_schedule(_weekdays("08:00"), next_due_at=None, now=due)
    assert seeded.action == "wait"
    assert seeded.next_due_at is not None and seeded.next_due_at.slot_key == "2026-12-24T15:00:00Z"

    # Cap counting over a very long sleep for frequent cron schedules.
    half_hourly = RuleWhen(kind="schedule", minute="0,30", hour="*", dom="*", month="*", dow="*", zone="UTC", missed_policy="skip")
    long_sleep = evaluate_schedule(
        half_hourly,
        next_due_at=datetime(2026, 1, 1, 0, 0, tzinfo=UTC),
        now=datetime(2026, 1, 10, 0, 10, tzinfo=UTC),
        max_counted_missed=50,
    )
    assert long_sleep.action == "skip"
    assert long_sleep.run_slot is None
    assert long_sleep.missed_count == 50
    assert long_sleep.missed_truncated is True

    # When waking exactly on a scheduled minute, cap counts only the earlier missed slots.
    every_minute = RuleWhen(kind="schedule", minute="*", hour="*", dom="*", month="*", dow="*", zone="UTC", missed_policy="skip")
    on_tick = evaluate_schedule(
        every_minute,
        next_due_at=datetime(2026, 1, 1, 0, 0, tzinfo=UTC),
        now=datetime(2026, 1, 10, 0, 0, tzinfo=UTC),
        max_counted_missed=50,
    )
    assert on_tick.action == "run"
    assert on_tick.missed_count == 50
    assert on_tick.missed_truncated is True
    assert on_tick.log_quiet is True

    # Default cap over a full day of every-minute slots scans each day once, not per missed slot.
    with patch("hypergravity_server.rules_schedule.resolve_wall_time", wraps=resolve_wall_time) as spy:
        overnight = evaluate_schedule(
            every_minute,
            next_due_at=datetime(2026, 1, 1, 0, 0, tzinfo=UTC),
            now=datetime(2026, 1, 2, 0, 0, tzinfo=UTC),
        )
    assert overnight.action == "run"
    assert overnight.missed_count == 1000
    assert overnight.missed_truncated is True
    # 12 days scanned across first (4), upcoming (3), latest (3), and _count_slots (2), vs 4.3M before.
    assert spy.call_count < 20_000


def test_detect_dst_note_across_seasons_and_zones() -> None:
    ref = datetime(2026, 12, 25, 16, 0, tzinfo=UTC)
    assert detect_dst_note(_weekdays("08:00"), reference=ref) == (None, None)
    assert detect_dst_note(_daily("02:30", zone="America/Denver"), reference=ref) == ("gap", DST_GAP_NOTE)
    assert detect_dst_note(_daily("01:30", zone="America/Denver"), reference=ref) == ("fold", DST_FOLD_NOTE)
    assert detect_dst_note(_daily("02:30", zone="UTC"), reference=ref) == (None, None)
    assert detect_dst_note(_daily("02:30", zone="America/Phoenix"), reference=ref) == (None, None)

    # Days immediately after a transition still detect the same-day or 371-day-ahead transition.
    assert detect_dst_note(
        _daily("02:30", zone="America/Denver"), reference=datetime(2026, 3, 8, 9, 30, tzinfo=UTC)
    ) == ("gap", DST_GAP_NOTE)
    assert parse_sentence(
        "Every day at 2:30 AM, run pytest.",
        zone="America/Denver",
        now=datetime(2026, 3, 11, 16, 0, tzinfo=UTC),
    ).dst_kind == "gap"
    assert parse_sentence(
        "Every day at 1:30 AM, run pytest.",
        zone="America/Denver",
        now=datetime(2026, 11, 4, 16, 0, tzinfo=UTC),
    ).dst_kind == "fold"


def test_parse_sentence_weekday_daily_weekly_and_interval() -> None:
    now = datetime(2026, 12, 25, 16, 0, tzinfo=UTC)
    preview = parse_sentence(
        "Every weekday at 8, look at new issues and prepare a fix for the easy ones.",
        zone="America/Denver",
        project_path="/work/harbor-api",
        now=now,
    )
    assert preview.recognized is True
    assert preview.spec is not None
    assert preview.spec.when.kind == "schedule"
    assert preview.spec.when.days == ("mon", "tue", "wed", "thu", "fri")
    assert preview.spec.when.time == "08:00"
    assert preview.spec.when.zone == "America/Denver"
    assert preview.last_three_runs == (
        "2026-12-23T15:00:00Z",
        "2026-12-24T15:00:00Z",
        "2026-12-25T15:00:00Z",
    )
    assert preview.dst_note is None
    assert preview.source == "parser"
    assert preview.to_dict()["parts"]["where"]["project_path"] == "/work/harbor-api"
    assert format_rule_toml(preview.spec)

    daily = parse_sentence("Every day at 2, run pytest, skip if asleep.", zone="America/Denver", now=now)
    assert daily.spec is not None
    assert daily.spec.when.time == "02:00"
    assert daily.spec.when.missed_policy == "skip"
    assert daily.dst_kind == "gap"
    assert daily.dst_note == DST_GAP_NOTE
    assert daily.spec.may_do.commands == ("pytest",)
    assert daily.spec.steps[0].kind == "command"

    weekly = parse_sentence("Weekly on Fridays, summarize open bugs with Codex.", zone="UTC", now=now)
    assert weekly.spec is not None
    assert weekly.spec.when.days == ("fri",)
    assert weekly.spec.when.time == "09:00"
    assert weekly.spec.who.agent == "codex"
    assert weekly.parse_note == DEFAULT_TIME_NOTE

    interval = parse_sentence("Every 15 minutes on weekdays, check build status.", zone="UTC", now=now)
    assert interval.spec is not None
    assert interval.spec.when.minute == "*/15"
    assert interval.spec.when.dow == "1-5"

    trailing = parse_sentence("Run pytest every Monday and Wednesday at 5:30 PM.", zone="UTC", now=now)
    assert trailing.spec is not None
    assert trailing.spec.when.days == ("mon", "wed")
    assert trailing.spec.when.time == "17:30"

    inline_zone = parse_sentence("Every day at 8:00 in America/New_York, run pytest.", zone="UTC", now=now)
    assert inline_zone.spec is not None
    assert inline_zone.spec.when.zone == "America/New_York"
    assert inline_zone.parts["steps"][0]["command"] == "pytest"

    path_after_time = parse_sentence("Every day at 8 in src/app.py, review changes.", zone="UTC", now=now)
    assert path_after_time.spec is not None
    assert path_after_time.spec.when.zone == "UTC"
    assert "src/app.py" in (path_after_time.spec.steps[0].prompt or "")

    colon_sep = parse_sentence("Every day at 8: run pytest.", zone="UTC", now=now)
    assert colon_sep.recognized is True
    assert colon_sep.spec is not None and colon_sep.spec.when.time == "08:00"
    assert colon_sep.parts["steps"][0]["command"] == "pytest"

    oxford = parse_sentence("Every Monday, Wednesday, and Friday at 2 PM, check PRs.", zone="UTC", now=now)
    assert oxford.spec is not None
    assert oxford.spec.when.days == ("mon", "wed", "fri")
    assert oxford.spec.when.time == "14:00"
    assert oxford.parse_note is None
    assert oxford.spec.steps[0].prompt == "Check PRs."

    oxford_weekly = parse_sentence("Weekly on Monday, Wednesday, and Friday at 2 PM, check PRs.", zone="UTC", now=now)
    assert oxford_weekly.spec is not None
    assert oxford_weekly.spec.when.days == ("mon", "wed", "fri")
    assert oxford_weekly.spec.when.time == "14:00"

    oxford_interval = parse_sentence("Every 15 minutes on Monday, Wednesday, and Friday, check build.", zone="UTC", now=now)
    assert oxford_interval.spec is not None
    assert oxford_interval.spec.when.dow == "1,3,5"
    assert oxford_interval.spec.steps[0].prompt == "Check build."

    for sentence_text in (
        "Every day at 12 at night, run pytest.",
        "Every night at 12, run pytest.",
        "Every day at 12 midnight, run pytest.",
    ):
        midnight = parse_sentence(sentence_text, zone="UTC", now=now)
        assert midnight.spec is not None
        assert midnight.spec.when.time == "00:00"
        assert midnight.spec.steps[0].command == "pytest"

    for sentence_text in (
        "Every day at 2, run pytest, do not skip if asleep.",
        "Every day at 2, run pytest, don't skip missed runs.",
        "Every day at 2, run pytest, never skip if asleep.",
    ):
        kept_once = parse_sentence(sentence_text, zone="UTC", now=now)
        assert kept_once.spec is not None
        assert kept_once.spec.when.missed_policy == "once"
        assert "skip" in (kept_once.spec.steps[0].prompt or "").lower()


def test_parse_sentence_events_gates_and_fallback() -> None:
    check_failed = parse_sentence("When a check fails on main, run pytest.", zone="UTC")
    assert check_failed.spec is not None
    assert check_failed.spec.when.kind == "local"
    assert check_failed.spec.when.event == "check_failed"
    assert check_failed.spec.when.branch == "main"
    assert check_failed.last_three_runs == ()

    merged = parse_sentence("When a branch is merged into main, summarize changes.", zone="UTC")
    assert merged.spec is not None
    assert merged.spec.when.kind == "local"
    assert merged.spec.when.event == "branch_merged"
    assert merged.spec.when.branch == "main"
    assert all(step.kind != "gate" for step in merged.spec.steps)

    limit_reset = parse_sentence("When my Claude limit resets, resume triage with Codex.", zone="UTC")
    assert limit_reset.spec is not None
    assert limit_reset.spec.when.kind == "local"
    assert limit_reset.spec.when.event == "limit_reset"
    assert limit_reset.spec.when.agent == "claude"
    assert limit_reset.spec.who.agent == "codex"

    labeled = parse_sentence(
        "When an issue is labeled bug or triage, prepare a fix with Claude Code.",
        zone="UTC",
    )
    assert labeled.spec is not None
    assert labeled.spec.when.kind == "github"
    assert labeled.spec.when.event == "issue_labeled"
    assert labeled.spec.when.labels == ("bug", "triage")

    labeled_collab = parse_sentence("When an issue is labeled bug by a collaborator, triage it.", zone="UTC")
    assert labeled_collab.spec is not None
    assert labeled_collab.spec.when.labels == ("bug",)
    assert labeled_collab.spec.when.author_filter == "collaborator"

    labeled_poll = parse_sentence("When an issue is labeled bug every 10 minutes, triage it.", zone="UTC")
    assert labeled_poll.spec is not None
    assert labeled_poll.spec.when.labels == ("bug",)
    assert labeled_poll.spec.when.interval_seconds == 600

    labeled_oxford = parse_sentence("When an issue is labeled bug, good, and ready, triage it.", zone="UTC")
    assert labeled_oxford.spec is not None
    assert labeled_oxford.spec.when.labels == ("bug", "good", "ready")
    assert labeled_oxford.spec.steps[0].prompt == "Triage it."

    pr_fail = parse_sentence(
        "When a PR check fails on release/v2 by a collaborator, investigate it.",
        zone="UTC",
    )
    assert pr_fail.spec is not None
    assert pr_fail.spec.when.kind == "github"
    assert pr_fail.spec.when.event == "pr_check_failed"
    assert pr_fail.spec.when.branch == "release/v2"
    assert pr_fail.spec.when.author_filter == "collaborator"

    webhook = parse_sentence("When a GitHub web message arrives, notify me.", zone="UTC")
    assert webhook.spec is not None
    assert webhook.spec.when.kind == "webhook"
    assert webhook.spec.when.scheme == "github"
    assert any(step.kind == "notify" for step in webhook.spec.steps)

    gated = parse_sentence("Every weekday at 8, fix issues and push to main.", zone="UTC")
    assert gated.spec is not None
    assert any(step.kind == "gate" and step.action == "push" and step.effect == "external_once" for step in gated.spec.steps)

    negated = parse_sentence("Every weekday at 8, fix issues and never push.", zone="UTC")
    assert negated.spec is not None
    assert all(step.kind != "gate" for step in negated.spec.steps)

    unknown = parse_sentence("Keep the repo tidy whenever it feels right.", zone="UTC")
    assert unknown.recognized is False
    assert unknown.spec is None
    assert unknown.parts["when"] is None
    assert unknown.last_three_runs == ()
    assert unknown.parse_note == UNRECOGNIZED_SCHEDULE_NOTE

    assert parse_sentence("Day 1 of sprint, run checks.", zone="UTC").recognized is False


def test_errors_and_secret_rejection() -> None:
    with pytest.raises(RuleScheduleError):
        resolve_wall_time(datetime(2026, 3, 8, 2, 30, tzinfo=UTC), DENVER)
    with pytest.raises(RuleScheduleError):
        next_scheduled_slot(_daily("08:00"), after=datetime(2026, 3, 8, 8, 0))
    with pytest.raises(RuleScheduleError):
        parse_sentence("Every day at 8, run checks.", zone="Mars/Olympus")
    with pytest.raises(RuleScheduleError):
        evaluate_schedule(_daily("08:00"), next_due_at=None, now=datetime(2026, 3, 8, 8, 0, tzinfo=UTC), grace_seconds=-1)
    with pytest.raises(RuleScheduleError):
        format_utc(datetime(2026, 3, 8, 8, 0))

    for bad in (
        "Every day at 25:00, run checks.",
        "Every day at 13 pm, run checks.",
        "Every 90 minutes, run checks.",
        "Every day at 8:60, run pytest.",
        "Weekly on Friday at 8:60, run pytest.",
        "Monthly on the 1st at 8:60, run pytest.",
        "Every day at 8:00:30, run pytest.",
        "Every day at 8:60 AM, run pytest.",
    ):
        assert parse_sentence(bad, zone="UTC").recognized is False

    with pytest.raises(RuleSecretError) as exc_info:
        parse_sentence(f"Every day at 8, call API with {FAKE_STRIPE}.", zone="UTC")
    assert FAKE_STRIPE not in str(exc_info.value)

    for secret_sentence, needle in (
        ("Keep tidy with password=“s3cr3t!”.", "s3cr3t!"),
        ("Keep tidy with api_key=“supersecretvalue”.", "supersecretvalue"),
    ):
        with pytest.raises(RuleSecretError) as exc_info:
            parse_sentence(secret_sentence, zone="UTC")
        assert needle not in str(exc_info.value)
