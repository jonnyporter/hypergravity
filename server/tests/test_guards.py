"""Stop guards, work state wiring, and local pre-write emptying protection."""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from hypergravity_server import words
from hypergravity_server.guards import (
    FileEmptiedError,
    GuardSettings,
    SessionGuard,
    check_file_emptied,
    error_signature,
    free_disk_gb,
    normalize_error,
)
from hypergravity_server.models import LastRun, SessionSummary, Work, WorkAsks, WorkGuard
from hypergravity_server.tools import (
    FileMutationPlan,
    build_tool_preview,
    commit_file_mutation,
    edit_file,
    execute_tool_detailed,
    preview_edit_file,
    preview_write_file,
    write_file,
)
from hypergravity_server.work import _ORDER, Facts, Landed, Now, WorkRecord, work_of
from hypergravity_server.work_details import Guard, Limit, clock

NOW = datetime(2026, 12, 25, 2, 14).astimezone()
STAMP = NOW.isoformat()
AT = clock(STAMP, NOW, past=True) or ""
YESTERDAY_STAMP = (NOW - timedelta(days=1)).isoformat()
YESTERDAY_AT = clock(YESTERDAY_STAMP, NOW, past=True) or ""
OLD_STAMP = (NOW - timedelta(days=10)).isoformat()
OLD_AT = clock(OLD_STAMP, NOW, past=True) or ""


def _session(outcome: str | None = "stopped", **more: Any) -> SessionSummary:
    run = None if outcome is None else LastRun(outcome=outcome, ended_at=STAMP)  # type: ignore[arg-type]
    return SessionSummary(
        **{
            "id": "s1",
            "title": "Importer retry",
            "workspace_path": "/work/harbor-api",
            "agent_mode": "agent",
            "model_id": "default",
            "created_at": STAMP,
            "updated_at": STAMP,
            "message_count": 2,
            "last_run": run,
            **more,
        }
    )


def _facts(**more: Any) -> Facts:
    return Facts(
        **{
            "branch": "hyg/retry",
            "is_own_folder": True,
            "target": "main",
            "files": 2,
            "added": 12,
            "removed": 4,
            "open_files": 2,
            "landed": Landed(state="open"),
            "clash": [],
            **more,
        }
    )


def _large_lines(n: int = 220) -> str:
    return "".join(f"line_{idx} = {idx}\n" for idx in range(n))


def test_guard_settings_defaults_and_bounds() -> None:
    cfg = GuardSettings()
    assert cfg.model_dump() == {
        "same_error_limit": 4,
        "no_progress_turns": 7,
        "no_progress_share": 0.05,
        "stall_seconds": 180,
        "emptied_min_lines": 200,
        "emptied_min_bytes": 8192,
        "min_free_disk_gb": 2.0,
        "max_run_disk_drop_gb": 5.0,
    }
    GuardSettings(
        same_error_limit=2,
        no_progress_turns=3,
        no_progress_share=0.01,
        stall_seconds=60,
        emptied_min_lines=20,
        emptied_min_bytes=512,
        min_free_disk_gb=0.5,
        max_run_disk_drop_gb=1.0,
    )
    GuardSettings(
        same_error_limit=20,
        no_progress_turns=30,
        no_progress_share=0.50,
        stall_seconds=1800,
        emptied_min_lines=5000,
        emptied_min_bytes=1048576,
        min_free_disk_gb=50.0,
        max_run_disk_drop_gb=100.0,
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("same_error_limit", 1),
        ("same_error_limit", 21),
        ("no_progress_turns", 2),
        ("no_progress_turns", 31),
        ("no_progress_share", 0.009),
        ("no_progress_share", 0.51),
        ("no_progress_share", float("nan")),
        ("stall_seconds", 59),
        ("stall_seconds", 1801),
        ("emptied_min_lines", 19),
        ("emptied_min_lines", 5001),
        ("emptied_min_bytes", 511),
        ("emptied_min_bytes", 1048577),
        ("min_free_disk_gb", 0.4),
        ("min_free_disk_gb", 50.1),
        ("min_free_disk_gb", float("inf")),
        ("max_run_disk_drop_gb", 0.9),
        ("max_run_disk_drop_gb", 100.1),
    ],
)
def test_guard_settings_rejects_out_of_range(field: str, value: Any) -> None:
    with pytest.raises(ValidationError):
        GuardSettings(**{field: value})


def test_same_error_normalizes_volatile_tokens_and_resets() -> None:
    a = "\x1b[31mFailed at 2026-12-25T02:14:00Z id 123e4567-e89b-12d3-a456-426614174000 ptr 0x7ff8a1b2c3d4 pid=412 in 1.25s\x1b[0m"
    b = "Failed at 2026-12-25T02:14:19Z id 987e6543-e21b-12d3-a456-426614174000 ptr 0x100200300 pid=998 in 45ms"
    assert normalize_error(a) == normalize_error(b)
    assert error_signature("run_command", a) == error_signature("run_command", b)
    assert error_signature("run_command", "expected 1 got 2") != error_signature("run_command", "expected 1 got 3")
    assert error_signature("run_command", "boom") != error_signature("edit_file", "boom")
    sig = error_signature("run_command", "Failed secret=VALUE")
    assert len(sig) == 64 and all(ch in "0123456789abcdef" for ch in sig)
    assert "secret" not in sig and "VALUE" not in sig
    assert error_signature("run_command", "Failed pid=412 id 123e4567-e89b-12d3-a456-426614174000") == (
        error_signature("run_command", "Failed pid=998 id 987e6543-e21b-12d3-a456-426614174000")
    )

    guard = SessionGuard(GuardSettings(same_error_limit=4), now_iso=lambda: STAMP)
    assert guard.record_error("run_command", a) is None
    assert guard.record_error("edit_file", "different error") is None
    assert guard.record_error("run_command", b) is None
    assert guard.record_error("run_command", a) is None
    tripped = guard.record_error("run_command", b)
    assert tripped == Guard(kind="same_error", count=4, at=STAMP, saved=True)

    guard.reset("same_error")
    assert guard.record_error("run_command", a) is None


def test_no_progress_turn_count_oscillation_and_reset() -> None:
    guard = SessionGuard(GuardSettings(no_progress_turns=3), now_iso=lambda: STAMP)
    guard.set_baseline("tree-a")
    assert guard.record_turn(state_fingerprint="tree-a") is None
    assert guard.record_turn(state_fingerprint="tree-b") is None  # New state resets counter.
    assert guard.record_turn(state_fingerprint="tree-a") is None  # Reverted to seen state (1).
    assert guard.record_turn(state_fingerprint="tree-b") is None  # Seen again (2).
    tripped = guard.record_turn(state_fingerprint="tree-a")
    assert tripped == Guard(kind="no_progress", count=3, at=STAMP, saved=True)

    # Reset keeps current state (tree-a) as baseline, so three more unchanged turns trip again.
    guard.reset("no_progress")
    assert guard.record_turn(state_fingerprint="tree-a") is None
    assert guard.record_turn(state_fingerprint="tree-a") is None
    assert guard.record_turn(state_fingerprint="tree-a") == Guard(kind="no_progress", count=3, at=STAMP, saved=True)


def test_no_progress_without_baseline_and_limit_share() -> None:
    no_base = SessionGuard(GuardSettings(no_progress_turns=3), now_iso=lambda: STAMP)
    assert no_base.record_turn(state_fingerprint="same") is None
    assert no_base.record_turn(state_fingerprint="same") is None
    assert no_base.record_turn(state_fingerprint="same") == Guard(kind="no_progress", count=3, at=STAMP, saved=True)

    by_flags = SessionGuard(GuardSettings(no_progress_turns=3), now_iso=lambda: STAMP)
    assert by_flags.record_turn(made_progress=False) is None
    assert by_flags.record_turn(made_progress=True) is None
    assert by_flags.record_turn(made_progress=False) is None
    assert by_flags.record_turn(made_progress=False) is None
    assert by_flags.record_turn(made_progress=False) is not None

    by_share = SessionGuard(GuardSettings(no_progress_turns=10, no_progress_share=0.05), now_iso=lambda: STAMP)
    assert by_share.record_turn(limit_used=0.25) is None
    # 0.30 - 0.25 has IEEE-754 rounding slightly under 0.05, so tolerance matters.
    tripped = by_share.record_turn(limit_used=0.30)
    assert tripped == Guard(kind="no_progress", count=2, at=STAMP, saved=True)

    # Reset preserves the last limit reading so a second jump after Continue trips immediately.
    by_share.reset("no_progress")
    assert by_share.record_turn(limit_used=0.30) is None
    assert by_share.record_turn(limit_used=0.40) == Guard(kind="no_progress", count=2, at=STAMP, saved=True)

    # A lower reading indicates a window reset and restarts the share baseline.
    by_share.reset("no_progress")
    assert by_share.record_turn(limit_used=0.02) is None
    assert by_share.record_turn(limit_used=0.06) is None
    assert by_share.record_turn(limit_used=0.07) is not None

    # Preserved limit baseline also applies when repeating the same state after reset.
    same_state = SessionGuard(GuardSettings(no_progress_turns=7, no_progress_share=0.05), now_iso=lambda: STAMP)
    same_state.set_baseline("tree-a", limit_used=0.25)
    assert same_state.record_turn(state_fingerprint="tree-a", limit_used=0.31) == Guard(
        kind="no_progress", count=1, at=STAMP, saved=True
    )
    same_state.reset("no_progress")
    assert same_state.record_turn(state_fingerprint="tree-a", limit_used=0.31) is None
    assert same_state.record_turn(state_fingerprint="tree-a", limit_used=0.41) == Guard(
        kind="no_progress", count=2, at=STAMP, saved=True
    )

    # Seeding limit_used without a state fingerprint must not trip on the first observed state.
    late_state = SessionGuard(GuardSettings(no_progress_turns=7, no_progress_share=0.05), now_iso=lambda: STAMP)
    late_state.set_baseline(limit_used=0.25)
    assert late_state.record_turn(state_fingerprint="after-edit", limit_used=0.30) is None
    assert late_state.record_turn(state_fingerprint="after-edit", limit_used=0.35) == Guard(
        kind="no_progress", count=2, at=STAMP, saved=True
    )


def test_stall_timer_and_reset() -> None:
    now = [100.0]
    guard = SessionGuard(GuardSettings(stall_seconds=180), clock=lambda: now[0], now_iso=lambda: STAMP)
    now[0] = 279.0
    assert guard.check_stall() is None
    now[0] = 280.0
    assert guard.check_stall() == Guard(kind="stall", count=180, seconds=180, at=STAMP, saved=True)

    guard.record_activity()
    now[0] = 400.0
    assert guard.check_stall() is None
    now[0] = 465.0
    assert guard.check_stall() == Guard(kind="stall", count=185, seconds=185, at=STAMP, saved=True)

    guard.reset("stall")
    assert guard.check_stall() is None


def test_file_emptied_cases() -> None:
    large = _large_lines(220).encode("utf-8")
    assert check_file_emptied("router.ts", b"", b"", at=STAMP) is None
    assert check_file_emptied("small.ts", b"a = 1\n" * 10, b"", at=STAMP) is None
    assert check_file_emptied("router.ts", large, b"", at=STAMP) == Guard(
        kind="file_emptied", count=220, at=STAMP, file="router.ts", saved=True, before=True
    )
    assert check_file_emptied("router.ts", large, b"  \n\t\n", at=STAMP) is not None
    assert check_file_emptied("router.ts", large, b"// stub\n", before=False, at=STAMP) == Guard(
        kind="file_emptied", count=220, at=STAMP, file="router.ts", saved=True, before=False
    )

    # Single-line minified file above byte threshold.
    minified = b"x" * 10_000
    assert check_file_emptied("bundle.js", minified, b"{}", at=STAMP) is not None
    assert check_file_emptied("bundle.js", minified, b"x" * 4_000, at=STAMP) is None

    # Legitimate refactor and same-size reformat onto one line stay allowed.
    assert check_file_emptied("router.ts", large, _large_lines(80).encode("utf-8"), at=STAMP) is None
    one_line = b" ".join(large.splitlines())
    assert check_file_emptied("router.ts", large, one_line, at=STAMP) is None

    # Many short lines replaced with a tiny placeholder are still blocked.
    short_lines = b"a\n" * 200
    assert check_file_emptied("list.txt", short_lines, b"placeholder text here\n", at=STAMP) is not None

    # 11-line wipes and stubs larger than 256 bytes / 5 lines stay blocked on big files.
    assert check_file_emptied("router.ts", large, b"//\n" * 11, at=STAMP) is not None
    huge_lines = _large_lines(1000).encode("utf-8")
    assert check_file_emptied("huge.ts", huge_lines, b"//\n" * 11, at=STAMP) is not None
    six_line_stub = (b"x" * 42 + b"\n") * 6  # 258 bytes, 6 lines
    assert check_file_emptied("huge.ts", huge_lines, six_line_stub, at=STAMP) is not None
    huge_minified = b"x" * 100_000
    assert check_file_emptied("bundle.js", huge_minified, b"x" * 257, at=STAMP) is not None


def test_disk_low_floor_drop_and_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reading = [20.0]
    guard = SessionGuard(
        GuardSettings(min_free_disk_gb=2.0, max_run_disk_drop_gb=5.0),
        workspace=tmp_path,
        free_disk=lambda _: reading[0],
        now_iso=lambda: STAMP,
    )
    assert guard.check_disk() is None
    reading[0] = 22.0
    assert guard.check_disk() is None
    reading[0] = 15.0
    assert guard.check_disk() == Guard(kind="disk_low", count=0, at=STAMP, saved=True, free_gb=15.0, drop_gb=5.0)

    guard.reset("disk_low")
    reading[0] = 14.0
    assert guard.check_disk() is None
    reading[0] = 1.96
    assert guard.check_disk() == Guard(kind="disk_low", count=0, at=STAMP, saved=True, free_gb=1.9, drop_gb=None)

    missing_child = tmp_path / "does" / "not" / "exist"
    assert (value := free_disk_gb(missing_child)) is not None and value >= 0.0

    def denied(_: Path) -> bool:
        raise PermissionError("permission denied")

    monkeypatch.setattr("hypergravity_server.guards.Path.exists", denied)
    assert free_disk_gb(tmp_path / "sub") is None

    def boom(_: Path) -> Any:
        raise OSError("unavailable")

    monkeypatch.setattr("hypergravity_server.guards.Path.exists", lambda _: True)
    monkeypatch.setattr("hypergravity_server.guards.shutil.disk_usage", boom)
    assert free_disk_gb(tmp_path) is None


def test_work_order_places_guard_right_after_limit() -> None:
    assert _ORDER.index("guard") == _ORDER.index("limit") + 1
    old = {"updated_at": "2026-12-20T10:00:00.000Z"}
    listed = [
        work_of(_session(has_pending_approval=True, **old), WorkRecord(), Now(asks=WorkAsks(kind="approval", id="a1"))),
        work_of(_session("error"), WorkRecord(limit=Limit(agent="claude", name="Claude Code")), Now()),
        work_of(_session("stopped"), WorkRecord(guard=Guard(kind="same_error", count=4, at=STAMP)), Now()),
        work_of(_session(), WorkRecord(facts=_facts(landed=Landed(state="lost", missing=2), open_files=0)), Now()),
    ]
    assert [w.why for w in listed] == ["approval", "limit", "guard", "lost"]
    assert [w.order for w in listed] == sorted(w.order for w in listed)


@pytest.mark.parametrize(
    ("guard", "can_go_back", "expected_line", "expected_saved", "expected_also"),
    [
        (
            Guard(kind="same_error", count=4, at=STAMP, saved=True),
            True,
            words.guard_same_error_saved(AT, 4),
            True,
            ["go_back"],
        ),
        (
            Guard(kind="same_error", count=4, at=STAMP, saved=False),
            True,
            words.guard_same_error(AT, 4),
            False,
            [],
        ),
        (
            Guard(kind="same_error", count=4, at=STAMP, saved=True),
            False,
            words.guard_same_error(AT, 4),
            False,
            [],
        ),
        (
            Guard(kind="same_error", count=4, at=YESTERDAY_STAMP, saved=True),
            True,
            words.guard_same_error(YESTERDAY_AT, 4),
            True,
            ["go_back"],
        ),
        (
            Guard(kind="same_error", count=4, at=OLD_STAMP, saved=True),
            True,
            words.guard_same_error(OLD_AT, 4),
            True,
            ["go_back"],
        ),
        (
            Guard(kind="no_progress", count=7, at=STAMP),
            True,
            words.guard_no_progress(AT, 7),
            True,
            ["go_back"],
        ),
        (
            Guard(kind="stall", count=180, seconds=180, at=STAMP),
            True,
            words.guard_stall(AT, 180),
            True,
            ["go_back"],
        ),
        (
            Guard(kind="file_emptied", count=240, at=STAMP, file="src/router.ts", before=True),
            True,
            words.guard_file_emptied("src/router.ts", True),
            True,
            ["go_back"],
        ),
        (
            Guard(kind="file_emptied", count=240, at=STAMP, file="src/router.ts", before=False),
            False,
            words.guard_file_emptied("src/router.ts", False),
            False,
            [],
        ),
        (
            Guard(kind="disk_low", count=0, at=STAMP, free_gb=1.8),
            True,
            words.guard_disk_low(AT, 1.8),
            True,
            ["go_back"],
        ),
        (
            Guard(kind="disk_low", count=0, at=STAMP, free_gb=195.0, drop_gb=5.0),
            True,
            words.guard_disk_dropped(AT, 5.0),
            True,
            ["go_back"],
        ),
    ],
)
def test_work_of_renders_every_guard_kind(
    guard: Guard,
    can_go_back: bool,
    expected_line: str,
    expected_saved: bool,
    expected_also: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("hypergravity_server.work.clock", partial(clock, now=NOW))
    record = WorkRecord(guard=guard, can_go_back=can_go_back, facts=_facts())
    work = work_of(_session(), record, Now())
    assert work.state == "needs_you"
    assert work.why == "guard"
    assert work.line == expected_line
    assert work.next is not None and work.next.do == "go_on"
    assert [step.do for step in work.also] == expected_also
    assert isinstance(work.guard, WorkGuard)
    assert work.guard.kind == guard.kind
    assert work.guard.saved is expected_saved
    assert work.guard.line == work.line


def test_work_record_guard_round_trip_back_compat_and_scrub() -> None:
    legacy = WorkRecord.model_validate_json('{"folder": "/work/a"}')
    assert legacy.guard is None
    assert "guard" not in legacy.model_dump_json(exclude_defaults=True)

    guard = Guard(kind="file_emptied", count=250, at=STAMP, file="secret-TOKEN.txt", before=True)
    record = WorkRecord(folder="/work/a", guard=guard)
    reloaded = WorkRecord.model_validate_json(record.model_dump_json(exclude_defaults=True))
    assert reloaded.guard == guard

    work = work_of(_session(), record, Now(), scrub=lambda s: s.replace("secret-TOKEN", "hidden"))
    assert "secret-TOKEN" not in work.line
    assert work.guard is not None
    assert "secret-TOKEN" not in work.guard.line
    assert work.guard.file == "hidden.txt"

    first = work_of(_session(), WorkRecord(guard=Guard(kind="same_error", count=4, at=STAMP)), Now())
    second = work_of(_session(), WorkRecord(guard=Guard(kind="same_error", count=5, at=STAMP)), Now())
    assert first.event_id != second.event_id
    disk_a = work_of(_session(), WorkRecord(guard=Guard(kind="disk_low", count=0, at=STAMP, free_gb=1.8)), Now())
    disk_b = work_of(_session(), WorkRecord(guard=Guard(kind="disk_low", count=0, at=STAMP, free_gb=0.9)), Now())
    assert disk_a.event_id != disk_b.event_id
    empty_before = work_of(
        _session(), WorkRecord(guard=Guard(kind="file_emptied", count=220, at=STAMP, file="router.ts", before=True)), Now()
    )
    empty_after = work_of(
        _session(), WorkRecord(guard=Guard(kind="file_emptied", count=220, at=STAMP, file="router.ts", before=False)), Now()
    )
    assert empty_before.event_id != empty_after.event_id
    stall_a = work_of(_session(), WorkRecord(guard=Guard(kind="stall", count=180, seconds=180, at=STAMP)), Now())
    stall_b = work_of(_session(), WorkRecord(guard=Guard(kind="stall", count=180, seconds=240, at=STAMP)), Now())
    assert stall_a.event_id != stall_b.event_id
    assert clock((NOW - timedelta(days=3)).isoformat(), NOW, past=True) == words.at_a_time(
        "2:14 AM", f"{(NOW - timedelta(days=3)):%A}"
    )
    assert YESTERDAY_AT == words.at_a_time("2:14 AM", words.YESTERDAY)
    old_dt = NOW - timedelta(days=10)
    assert OLD_AT == words.at_a_time("2:14 AM", f"{old_dt:%b} {old_dt.day}")
    # Older Work JSON without guard still decodes cleanly.
    old_work = Work.model_validate({"state": "done", "why": "answered", "line": "Answered"})
    assert old_work.guard is None


async def test_tools_block_local_emptying_writes_before_truncation(tmp_path: Path) -> None:
    big_text = _large_lines(220)
    big = tmp_path / "router.ts"
    big.write_text(big_text, encoding="utf-8")

    for content in ("", "   \n\t\n", "// stub\n"):
        with pytest.raises(FileEmptiedError) as exc:
            write_file(tmp_path, "router.ts", content)
        assert exc.value.guard.kind == "file_emptied"
        assert exc.value.guard.before is True
        assert big.read_text(encoding="utf-8") == big_text

    with pytest.raises(FileEmptiedError):
        preview_write_file(tmp_path, "router.ts", "")
    with pytest.raises(FileEmptiedError):
        build_tool_preview(tmp_path, "write_file", {"path": "router.ts", "content": ""})
    with pytest.raises(FileEmptiedError):
        await execute_tool_detailed(tmp_path, "write_file", {"path": "router.ts", "content": ""})

    with pytest.raises(FileEmptiedError):
        edit_file(tmp_path, "router.ts", big_text, "")
    with pytest.raises(FileEmptiedError):
        preview_edit_file(tmp_path, "router.ts", big_text, "pass\n")
    assert big.read_text(encoding="utf-8") == big_text

    # Direct commit_file_mutation with a prebuilt plan is blocked before disk.replace.
    raw = big.read_bytes()
    plan = FileMutationPlan(
        workspace_root=str(tmp_path),
        rel_path="router.ts",
        expected_existed=True,
        expected_sha256=hashlib.sha256(raw).hexdigest(),
        proposed_bytes=b"",
        summary="Overwrite file: router.ts",
        diff_preview="",
        operation="write_file",
    )
    with pytest.raises(FileEmptiedError):
        commit_file_mutation(plan)
    with pytest.raises(FileEmptiedError):
        await execute_tool_detailed(
            tmp_path, "write_file", {"path": "router.ts", "content": ""}, mutation_plan=plan
        )
    assert big.read_bytes() == raw

    # Single-line minified file above byte limit is blocked too.
    minified = tmp_path / "bundle.js"
    minified_text = "x" * 9000
    minified.write_text(minified_text, encoding="utf-8")
    with pytest.raises(FileEmptiedError) as byte_exc:
        write_file(tmp_path, "bundle.js", "{}")
    assert "bytes" in str(byte_exc.value)
    assert minified.read_text(encoding="utf-8") == minified_text

    # Small files, new empty files, refactors, and custom settings behave as configured.
    write_file(tmp_path, "empty_new.txt", "")
    assert (tmp_path / "empty_new.txt").read_text(encoding="utf-8") == ""

    small = tmp_path / "small.txt"
    small.write_text("a\n" * 25, encoding="utf-8")
    write_file(tmp_path, "small.txt", "")
    assert small.read_text(encoding="utf-8") == ""

    small.write_text("a\n" * 25, encoding="utf-8")
    with pytest.raises(FileEmptiedError):
        write_file(tmp_path, "small.txt", "", guard_settings=GuardSettings(emptied_min_lines=20))
    assert small.read_text(encoding="utf-8") == "a\n" * 25

    write_file(tmp_path, "router.ts", _large_lines(80))
    assert len(big.read_text(encoding="utf-8").splitlines()) == 80


def test_tools_block_env_emptying_without_leaking_values(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    secret = "super_secret_token_value_998877"
    content = "".join(f"KEY_{idx}={secret}_{idx}\n" for idx in range(210))
    env_file.write_text(content, encoding="utf-8")

    with pytest.raises(FileEmptiedError) as exc:
        write_file(tmp_path, ".env", "")
    assert secret not in str(exc.value)
    assert exc.value.guard.file == ".env"
    assert env_file.read_text(encoding="utf-8") == content
