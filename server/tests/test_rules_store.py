"""Tests for the durable rule store, shared journal, secret store, global redaction, and atomic writes."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import sqlite3
import stat
import sys
from pathlib import Path

if sys.platform != "win32":
    import fcntl
else:
    fcntl = None  # type: ignore[assignment]

import pytest

from hypergravity_server import words
from hypergravity_server.db import Database
from hypergravity_server.files import disk, keeping
from hypergravity_server.files.hiding import Values
from hypergravity_server.files.net import Nets, get_global_values, set_global_source, set_global_values
from hypergravity_server.files.spots import Refused
from hypergravity_server.rules_file import (
    MAX_FILE_BYTES,
    RuleFileError,
    RuleMayDo,
    RuleSecretError,
    RuleSpec,
    RuleStep,
    RuleStop,
    RuleWhen,
    RuleWhere,
    RuleWho,
    format_rule_toml,
    rule_hash,
)
from hypergravity_server.rules_store import (
    MAX_RESULT_JSON_BYTES,
    WEBHOOK_GLOBAL_SOURCE,
    RuleFileConflictError,
    RuleKeyUnavailableError,
    RuleStoreError,
    RulesStore,
    append_instruction_line,
    append_journal_event,
    delete_rule_toml,
    file_sha256,
    load_open_runs,
    read_rule_toml,
    step_idempotency_key,
    write_rule_toml,
)

EXPECTED_TABLES = {
    "rule_globals",
    "rules_state",
    "rule_runs",
    "rule_step_runs",
    "rule_journal_events",
    "rule_deliveries",
    "rule_pending_events",
    "rule_suggestions",
    "rule_dismissals",
}


def _sample_spec(slug: str = "triage-issues", *, name: str = "Triage issues") -> RuleSpec:
    return RuleSpec(
        schema=1,
        id=slug,
        name=name,
        sentence="Every weekday at 8, look at new issues.",
        when=RuleWhen(kind="schedule", days=("mon", "tue", "wed", "thu", "fri"), time="08:00", zone="America/Denver"),
        where=RuleWhere(project_rel=".", session="new", copy=True),
        who=RuleWho(agent="codex", model="default", effort="medium"),
        may_do=RuleMayDo(mode="agent", commands=("pytest",), paths=("src/",)),
        stop=RuleStop(),
        steps=(RuleStep(id="read_issues", kind="agent", effect="read_only", prompt="List open bugs."),),
    )


async def _make_store(tmp_path: Path) -> tuple[Database, RulesStore]:
    db = Database(tmp_path / "hypergravity.db")
    await db.init()
    store = RulesStore(db)
    await store.start()
    return db, store


@pytest.fixture(autouse=True)
def _clean_global_sources() -> None:
    set_global_values(None)
    set_global_source(WEBHOOK_GLOBAL_SOURCE, None)
    set_global_source("hosts_trackers", None)
    set_global_source("mcp", None)
    yield
    set_global_values(None)
    set_global_source(WEBHOOK_GLOBAL_SOURCE, None)
    set_global_source("hosts_trackers", None)
    set_global_source("mcp", None)


async def test_schema_creates_nine_tables_columns_and_indexes(tmp_path: Path) -> None:
    db, _ = await _make_store(tmp_path)
    async with db._connect() as conn:
        await conn.execute("PRAGMA synchronous = NORMAL")
        async with conn.execute("PRAGMA synchronous") as cur:
            assert (await cur.fetchone())[0] == 1  # NORMAL
        await db._configure_conn(conn, synchronous="FULL")
        async with conn.execute("PRAGMA synchronous") as cur:
            assert (await cur.fetchone())[0] == 2  # FULL
        async with conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'") as cur:
            tables = {str(row[0]) for row in await cur.fetchall()}
        assert EXPECTED_TABLES <= tables

        async with conn.execute("PRAGMA table_info(rule_journal_events)") as cur:
            journal_cols = {str(row[1]) for row in await cur.fetchall()}
        assert "detail_json" in journal_cols

        async with conn.execute("PRAGMA table_info(rule_suggestions)") as cur:
            suggestion_cols = {str(row[1]) for row in await cur.fetchall()}
        assert {"fingerprint", "last_offered_at"} <= suggestion_cols

        async with conn.execute("PRAGMA table_info(rule_dismissals)") as cur:
            dismissal_rows = await cur.fetchall()
        dismissal_cols = {str(row[1]) for row in dismissal_rows}
        pk_cols = [str(row[1]) for row in sorted((r for r in dismissal_rows if r[5] > 0), key=lambda r: r[5])]
        assert "pattern_json" in dismissal_cols
        assert pk_cols == ["project_path", "fingerprint"]

        async with conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'index' AND tbl_name = 'rule_step_runs'"
        ) as cur:
            index_sql = "\n".join(str(row[0] or "") for row in await cur.fetchall())
        assert "WHERE effect = 'external_once'" in index_sql

    with pytest.raises(ValueError):
        async with db._connect() as conn:
            await db._configure_conn(conn, synchronous="BOGUS")


async def test_globals_and_rule_state_lifecycle(tmp_path: Path) -> None:
    _, store = await _make_store(tmp_path)
    assert await store.get_globals() == {"id": 1, "paused_all": 0, "disk_paused": 0, "updated_at": ""}
    updated = await store.set_globals(paused_all=True)
    assert updated["paused_all"] == 1 and updated["disk_paused"] == 0
    updated = await store.set_globals(disk_paused=True)
    assert updated["paused_all"] == 1 and updated["disk_paused"] == 1

    state = await store.upsert_rule_state(
        "triage",
        project_path="/work/alpha",
        file_path=".hypergravity/rules/triage.toml",
        enabled=True,
        enabled_hash="abc123",
        hook_id="hook-1",
    )
    assert state["enabled"] == 1 and state["hook_id"] == "hook-1"
    assert await store.get_rule_state_by_hook("hook-1") == state
    assert await store.list_rule_states(project_path="/work/alpha") == [state]
    assert await store.list_rule_states(project_path="/work/beta") == []

    changed = await store.update_rule_state("triage", paused_reason="file_changed", enabled=False)
    assert changed is not None and changed["enabled"] == 0 and changed["paused_reason"] == "file_changed"

    secret = "whsec_live_delete_test_value_123456"
    store.secrets.set_secret("hook-1", secret)
    await store.record_delivery("hook-1", "deliv-1")
    await store.enqueue_pending_event(rule_id="triage", source="webhook", summary_json={"n": 1})

    removed = await store.delete_rule_state("triage")
    assert removed is not None and removed["id"] == "triage"
    assert await store.get_rule_state("triage") is None
    assert await store.has_delivery("hook-1", "deliv-1") is False
    assert await store.due_pending_rule_ids(now="2099-01-01T00:00:00Z") == []
    assert store.secrets.has_secret("hook-1") is False


async def test_runs_idempotency_external_once_and_result_cap(tmp_path: Path) -> None:
    _, store = await _make_store(tmp_path)
    run_one = await store.create_run(owner_kind="rule", owner_id="r1", rule_id="r1", trigger_kind="schedule", slot_key="2026-12-26T15:00Z")
    with pytest.raises(sqlite3.IntegrityError):
        await store.create_run(owner_kind="rule", owner_id="r1", rule_id="r1", trigger_kind="schedule", slot_key="2026-12-26T15:00Z")
    # Different owner_kind can reuse slot_key, and NULL slot_key allows repeated manual runs.
    await store.create_run(owner_kind="night", owner_id="r1", rule_id=None, trigger_kind="night", slot_key="2026-12-26T15:00Z")
    await store.create_run(owner_kind="rule", owner_id="r1", rule_id="r1", trigger_kind="manual", slot_key=None)
    await store.create_run(owner_kind="rule", owner_id="r1", rule_id="r1", trigger_kind="manual", slot_key=None)

    rid = str(run_one["run_id"])
    step1 = await store.begin_step(run_id=rid, owner_kind="rule", owner_id="r1", step_id="read", attempt=1, kind="agent", effect="read_only")
    expected_key1 = hashlib.sha256(f"{rid}:read:1".encode()).hexdigest()
    assert step1["idempotency_key"] == step_idempotency_key(rid, "read", 1) == expected_key1
    step2 = await store.begin_step(run_id=rid, owner_kind="rule", owner_id="r1", step_id="read", attempt=2, kind="agent", effect="read_only")
    assert step2["idempotency_key"] != step1["idempotency_key"]
    assert len(await store.list_steps(rid)) == 2

    with pytest.raises(sqlite3.IntegrityError):
        await store.begin_step(run_id=rid, owner_kind="rule", owner_id="r1", step_id="read", attempt=1, kind="agent", effect="read_only")

    await store.begin_step(run_id=rid, owner_kind="rule", owner_id="r1", step_id="push", attempt=1, kind="gate", effect="external_once")
    with pytest.raises(sqlite3.IntegrityError):
        await store.begin_step(run_id=rid, owner_kind="rule", owner_id="r1", step_id="push", attempt=2, kind="gate", effect="external_once")

    huge = {"output": "é" * (MAX_RESULT_JSON_BYTES + 2000)}
    updated = await store.update_step(str(step1["step_run_id"]), state="succeeded", result_json=huge)
    assert updated is not None
    raw_result = str(updated["result_json"])
    assert len(raw_result.encode("utf-8")) <= MAX_RESULT_JSON_BYTES
    parsed = json.loads(raw_result)
    assert parsed["truncated"] is True


async def test_open_runs_journal_and_two_projects_same_fingerprint(tmp_path: Path) -> None:
    db, store = await _make_store(tmp_path)
    rule_open = await store.create_run(owner_kind="rule", owner_id="r1", rule_id="r1", trigger_kind="schedule", state="uncertain")
    await store.begin_step(run_id=str(rule_open["run_id"]), owner_kind="rule", owner_id="r1", step_id="send", attempt=1, kind="gate", effect="external_once", state="uncertain")
    await store.create_run(owner_kind="rule", owner_id="r1", rule_id="r1", trigger_kind="manual", state="succeeded", ended_at="2026-12-26T01:00:00Z")

    night_open = await store.create_run(owner_kind="night", owner_id="nt-1", trigger_kind="night", state="dispatching")
    await store.create_run(owner_kind="night", owner_id="nt-2", trigger_kind="night", state="ready", ended_at="2026-12-26T01:00:00Z")

    # Started steps sort before pending steps whose started_at is NULL.
    ordered_run = await store.create_run(owner_kind="rule", owner_id="r-order", rule_id="r-order", trigger_kind="manual", state="running")
    ordered_rid = str(ordered_run["run_id"])
    await store.begin_step(run_id=ordered_rid, owner_kind="rule", owner_id="r-order", step_id="read", attempt=1, kind="agent", effect="read_only", state="running", started_at="2026-12-26T10:00:00Z")
    await store.begin_step(run_id=ordered_rid, owner_kind="rule", owner_id="r-order", step_id="send", attempt=1, kind="gate", effect="external_once", state="pending")
    assert [s["step_id"] for s in await store.list_steps(ordered_rid)] == ["read", "send"]
    open_by_id = {r["run_id"]: r for r in await load_open_runs(db, "rule")}
    assert [s["step_id"] for s in open_by_id[ordered_rid]["steps"]] == ["read", "send"]

    open_rules = await load_open_runs(db, "rule")
    assert sorted(r["run_id"] for r in open_rules) == sorted([rule_open["run_id"], ordered_rid])
    assert len(open_by_id[rule_open["run_id"]]["steps"]) == 1

    open_night = await load_open_runs(db, "night")
    assert [r["run_id"] for r in open_night] == [night_open["run_id"]]

    secret_token = "sk_live_51TestSecret999999"
    fp = "use-single-quotes-tests"
    ev_a = await append_journal_event(
        db,
        run_id=str(rule_open["run_id"]),
        owner_kind="rule",
        owner_id="r1",
        event_kind="suggestion_offered",
        detail_json={"project_path": "/work/alpha", "fingerprint": fp, "note": f"seen {secret_token}"},
    )
    ev_b = await append_journal_event(
        db,
        run_id=str(night_open["run_id"]),
        owner_kind="night",
        owner_id="nt-1",
        event_kind="suggestion_offered",
        detail_json={"project_path": "/work/beta", "fingerprint": fp, "note": "clean"},
    )
    assert ev_a["seq"] < ev_b["seq"]
    assert secret_token not in str(ev_a["detail_json"])
    assert json.loads(str(ev_a["detail_json"]))["project_path"] == "/work/alpha"
    assert json.loads(str(ev_b["detail_json"]))["project_path"] == "/work/beta"

    # Overlapping shorter extra secret must not expose suffix of longer global secret.
    short_vals = Values()
    short_vals.learn(".env", "SHORT_KEY=abc123def4567")
    long_vals = Values()
    long_vals.learn("rules_webhooks", '{"WEBHOOK_SECRET": "abc123def456789012345678"}')
    set_global_source(WEBHOOK_GLOBAL_SOURCE, long_vals)
    overlap_ev = await append_journal_event(
        db,
        run_id=str(rule_open["run_id"]),
        owner_kind="rule",
        owner_id="r1",
        event_kind="overlap_test",
        detail_json={"note": "abc123def456789012345678"},
        extra_values=short_vals,
    )
    overlap_note = json.loads(str(overlap_ev["detail_json"]))["note"]
    assert "89012345678" not in overlap_note
    assert "abc123def4567" not in overlap_note
    assert overlap_note == "(hidden: WEBHOOK_SECRET)"
    set_global_source(WEBHOOK_GLOBAL_SOURCE, None)

    sug_a = await store.create_suggestion(
        source="correction",
        project_path="/work/alpha",
        fingerprint=fp,
        target="AGENTS.md",
        sentence="Use single quotes in tests.",
        draft_content="- Use single quotes in tests.",
        evidence_json={"sessions": ["a1", "a2", "a3"]},
        last_offered_at="2026-12-26T00:00:00Z",
    )
    sug_b = await store.create_suggestion(
        source="correction",
        project_path="/work/beta",
        fingerprint=fp,
        target="CLAUDE.md",
        sentence="Use single quotes in tests.",
        draft_content="- Use single quotes in tests.",
        evidence_json={"sessions": ["b1", "b2", "b3"]},
        last_offered_at="2026-12-26T00:00:00Z",
    )
    assert len(await store.list_suggestions(project_path="/work/alpha")) == 1
    assert len(await store.list_suggestions(project_path="/work/beta")) == 1
    await store.update_suggestion(str(sug_a["id"]), status="dismissed")
    assert await store.list_suggestions(project_path="/work/alpha") == []
    assert [s["id"] for s in await store.list_suggestions(project_path="/work/beta")] == [sug_b["id"]]

    await store.save_dismissal(project_path="/work/alpha", fingerprint=fp, pattern_json={"tokens": ["single", "quote"]}, reason="never")
    await store.save_dismissal(project_path="/work/beta", fingerprint=fp, pattern_json={"tokens": ["single", "quote"]}, reason="snooze", snooze_until="2027-01-09T00:00:00Z")
    assert (await store.get_dismissal("/work/alpha", fp))["reason"] == "never"
    assert (await store.get_dismissal("/work/beta", fp))["reason"] == "snooze"
    assert await store.delete_dismissal("/work/alpha", fp) is True
    assert await store.get_dismissal("/work/alpha", fp) is None
    assert (await store.get_dismissal("/work/beta", fp))["reason"] == "snooze"


async def test_webhook_secret_store_503_encryption_and_rotation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db, store = await _make_store(tmp_path)
    await store.upsert_rule_state("hook-rule", project_path="/work/a", file_path=".hypergravity/rules/h.toml", hook_id="h1")
    await store.upsert_rule_state("other-rule", project_path="/work/b", file_path=".hypergravity/rules/o.toml", hook_id="h2")

    first = "whsec_first_secret_1234567890abcdef"
    store.secrets.set_secret("h1", first)
    assert store.secrets.get_secret("h1") == first
    assert await store.record_delivery("h1", "d1") is True
    assert await store.record_delivery("h1", "d1") is False
    assert await store.record_delivery("h2", "d1") is True

    # Ensure plaintext secret never appears in secret blobs or SQLite DB files.
    secrets_dir = tmp_path / "rule-secrets"
    for item in secrets_dir.iterdir():
        assert first.encode() not in item.read_bytes()
    assert first.encode() not in db.db_path.read_bytes()

    # Key unavailable returns 503 error and leaves existing secret + deliveries intact.
    with monkeypatch.context() as mp:
        mp.setattr(keeping, "key_of_this_mac", lambda **kw: None)
        with pytest.raises(RuleKeyUnavailableError) as exc_info:
            store.secrets.set_secret("h2", "whsec_should_not_save_123456")
        assert exc_info.value.status_code == 503
        assert exc_info.value.detail == words.RULE_KEY_UNAVAILABLE
        with pytest.raises(RuleKeyUnavailableError) as exc_rot:
            await store.rotate_webhook_secret("hook-rule")
        assert exc_rot.value.status_code == 503
        assert await store.has_delivery("h1", "d1") is True

    # Rotate once key is available again: clears deliveries only for h1.
    hook_id, rotated = await store.rotate_webhook_secret("hook-rule")
    assert hook_id == "h1" and rotated != first
    assert store.secrets.get_secret("h1") == rotated
    assert await store.has_delivery("h1", "d1") is False
    assert await store.has_delivery("h2", "d1") is True

    # Reads pass create=False once per call and never trigger key creation.
    set_global_source(WEBHOOK_GLOBAL_SOURCE, None)
    reloaded = RulesStore(db)
    key_calls: list[dict[str, object]] = []
    real_mac_key = keeping.key_of_this_mac

    def _recording_key(**kw: object) -> bytes | None:
        key_calls.append(dict(kw))
        return real_mac_key(**kw)

    with monkeypatch.context() as mp:
        mp.setattr(keeping, "key_of_this_mac", _recording_key)
        assert store.secrets.get_secret("h1") == rotated
        assert key_calls == [{"create": False}]
        key_calls.clear()
        store.secrets.set_secret("h2", "whsec_second_secret_9876543210")
        key_calls.clear()
        assert reloaded.secrets.load_all_into_global() == 2
        assert key_calls == [{"create": False}]

    # Fresh store reloads secrets into global Nets scrubber.
    set_global_source(WEBHOOK_GLOBAL_SOURCE, None)
    reloaded = RulesStore(db)
    await reloaded.start()
    nets = Nets()
    assert rotated not in nets.out_of("s1", f"leaked {rotated} in output")


async def test_rotate_webhook_secret_rolls_back_on_db_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db, store = await _make_store(tmp_path)
    await store.upsert_rule_state("hook-rule", project_path="/work/a", file_path=".hypergravity/rules/h.toml", hook_id="h1")
    original = "whsec_original_secret_1234567890"
    store.secrets.set_secret("h1", original)
    await store.record_delivery("h1", "d1")

    async def _boom(_fn):
        raise sqlite3.OperationalError("disk full")

    with monkeypatch.context() as mp:
        mp.setattr(db, "_run_write", _boom)
        with pytest.raises(sqlite3.OperationalError):
            await store.rotate_webhook_secret("hook-rule", new_secret="whsec_new_secret_1234567890")

    assert store.secrets.get_secret("h1") == original
    assert await store.has_delivery("h1", "d1") is True


async def test_webhook_secret_index_errors_and_rollback_safety(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db, store = await _make_store(tmp_path)
    await store.upsert_rule_state("r1", project_path="/work/a", file_path=".hypergravity/rules/a.toml", hook_id="h1")
    await store.upsert_rule_state("r2", project_path="/work/b", file_path=".hypergravity/rules/b.toml", hook_id="h2")
    s1 = "whsec_index_one_1234567890abcdef"
    s2 = "whsec_index_two_1234567890abcdef"
    s3 = "whsec_index_three_1234567890abcd"
    store.secrets.set_secret("h1", s1)
    store.secrets.set_secret("h2", s2)

    # Corrupt index.json raises instead of wiping existing hooks.
    index_path = tmp_path / "rule-secrets" / "index.json"
    saved_index = index_path.read_bytes()
    index_path.write_text("{corrupt", encoding="utf-8")
    with pytest.raises(RuleStoreError):
        store.secrets.set_secret("h3", s3)
    with pytest.raises(RuleStoreError):
        store.secrets.prepare_rotation("h1", s3)
    with pytest.raises(RuleStoreError):
        store.secrets.delete_secret("h1")
    assert index_path.read_text(encoding="utf-8") == "{corrupt"

    # Symlinked index.json raises Refused instead of overwriting.
    index_path.unlink()
    outside = tmp_path / "outside.json"
    outside.write_bytes(saved_index)
    index_path.symlink_to(outside)
    with pytest.raises(Refused):
        store.secrets.set_secret("h3", s3)
    assert index_path.is_symlink()
    index_path.unlink()
    index_path.write_bytes(saved_index)

    # Permission error reading index.json propagates instead of wiping existing hooks.
    def _eacces(*_args: object, **_kwargs: object) -> object:
        raise OSError(errno.EACCES, "Permission denied")

    with monkeypatch.context() as mp:
        mp.setattr("hypergravity_server.rules_store._read_regular_no_symlink", _eacces)
        with pytest.raises(OSError) as exc_acc:
            store.secrets.set_secret("h3", s3)
        assert exc_acc.value.errno == errno.EACCES
    assert index_path.read_bytes() == saved_index
    assert store.secrets.get_secret("h1") == s1
    assert store.secrets.get_secret("h2") == s2

    # Rollback failure on ENOSPC keeps the live new_kept_id blob instead of unlinking it.
    new_s1 = "whsec_rotated_live_1234567890abc"
    real_save = store.secrets._save_index_locked

    async def _db_enospc(_fn):
        raise sqlite3.OperationalError("disk full")

    def _fail_rollback(index):
        raise OSError(errno.ENOSPC, "No space left on device")

    old_kept_id, new_kept_id = store.secrets.prepare_rotation("h1", new_s1)
    with monkeypatch.context() as mp:
        mp.setattr(store.secrets, "_save_index_locked", _fail_rollback)
        with pytest.raises(OSError) as exc_rb:
            store.secrets.rollback_rotation("h1", old_kept_id, new_kept_id)
        assert exc_rb.value.errno == errno.ENOSPC
    assert (tmp_path / "rule-secrets" / new_kept_id).is_file()
    assert store.secrets.get_secret("h1") == new_s1

    # Concurrent add/delete during rotation survives rollback without losing h3 or resurrecting h2.
    store.secrets._save_index_locked = real_save
    store.secrets.set_secret("h3", s3)
    store.secrets.delete_secret("h2")
    store.secrets.rollback_rotation("h1", old_kept_id, new_kept_id)
    assert store.secrets.get_secret("h1") == s1
    assert store.secrets.get_secret("h2") is None
    assert store.secrets.get_secret("h3") == s3

    # Rollback does not resurrect a hook deleted concurrently.
    old_id2, new_id2 = store.secrets.prepare_rotation("h1", new_s1)
    store.secrets.delete_secret("h1")
    store.secrets.rollback_rotation("h1", old_id2, new_id2)
    assert store.secrets.get_secret("h1") is None

    # Rollback when old_kept_id is None removes the entry without leaving it behind.
    with monkeypatch.context() as mp:
        mp.setattr(db, "_run_write", _db_enospc)
        with pytest.raises(sqlite3.OperationalError):
            await store.rotate_webhook_secret("r1", new_secret=new_s1)
    assert store.secrets.get_secret("h1") is None


async def test_global_sources_coexist_without_overwriting() -> None:
    mcp_vals = Values()
    mcp_vals.learn("mcp", '{"MCP_TOKEN": "mcp-secret-token-111111"}')
    hook_vals = Values()
    hook_vals.learn("rules_webhooks", '{"WEBHOOK_SECRET": "hook-secret-token-222222"}')
    tracker_vals = Values()
    tracker_vals.learn("hosts_trackers", '{"TRACKER_TOKEN": "tracker-secret-token-333333"}')

    set_global_source("mcp", mcp_vals)
    set_global_source(WEBHOOK_GLOBAL_SOURCE, hook_vals)
    set_global_source("hosts_trackers", tracker_vals)

    nets = Nets()
    text = "a=mcp-secret-token-111111 b=hook-secret-token-222222 c=tracker-secret-token-333333"
    scrubbed = nets.out_of("s1", text)
    assert "mcp-secret-token-111111" not in scrubbed
    assert "hook-secret-token-222222" not in scrubbed
    assert "tracker-secret-token-333333" not in scrubbed

    # In-place additions and clearing one source keep the others active.
    hook_vals.learn("rules_webhooks", '{"WEBHOOK_SECRET": "hook-secret-token-444444"}')
    assert "hook-secret-token-444444" not in nets.out_of("s1", "x=hook-secret-token-444444")

    set_global_source("hosts_trackers", None)
    combined = get_global_values()
    assert combined is not None
    after = combined.out_of(text)
    assert "mcp-secret-token-111111" not in after
    assert "hook-secret-token-222222" not in after
    assert "tracker-secret-token-333333" in after


async def test_pending_events_coalescing_and_batch_limit(tmp_path: Path) -> None:
    _, store = await _make_store(tmp_path)
    first = await store.enqueue_pending_event(
        rule_id="r1",
        source="webhook",
        summary_json={"idx": 0},
        received_at="2026-12-26T10:00:00Z",
    )
    assert first["flush_at"] == "2026-12-26T10:01:00Z"
    second = await store.enqueue_pending_event(
        rule_id="r1",
        source="webhook",
        summary_json={"idx": 1},
        received_at="2026-12-26T10:00:25Z",
    )
    assert second["flush_at"] == "2026-12-26T10:01:00Z"

    for i in range(2, 55):
        await store.enqueue_pending_event(
            rule_id="r1",
            source="github",
            summary_json={"idx": i},
            received_at="2026-12-26T10:00:30Z",
        )
    assert await store.due_pending_rule_ids(now="2026-12-26T10:00:59Z") == []
    assert await store.due_pending_rule_ids(now="2026-12-26T10:01:00Z") == ["r1"]
    batch = await store.drain_pending_events("r1", max_batch=50, now="2026-12-26T10:01:00Z")
    assert len(batch) == 50
    rest = await store.drain_pending_events("r1", max_batch=50, now="2026-12-26T10:01:00Z")
    assert len(rest) == 5


def test_atomic_rule_toml_and_instruction_writes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = tmp_path / "project"
    project.mkdir()
    spec = _sample_spec()

    # Non-None expected_hash on missing directory fails without creating empty folders.
    with pytest.raises(RuleFileConflictError):
        write_rule_toml(project, spec, expected_hash="0" * 64)
    assert not (project / ".hypergravity").exists()

    written = write_rule_toml(project, spec, expected_hash=None)
    assert written.rel_path == ".hypergravity/rules/triage-issues.toml"
    parsed, text, digest = read_rule_toml(project, spec.id)
    assert parsed == spec and digest == written.sha256
    assert text == format_rule_toml(spec)
    assert file_sha256(project, written.rel_path) == digest

    with pytest.raises(RuleFileConflictError) as exc_exists:
        write_rule_toml(project, spec, expected_hash=None)
    assert exc_exists.value.status_code == 409
    with pytest.raises(RuleFileConflictError):
        write_rule_toml(project, spec, expected_hash="0" * 64)

    # Mode is preserved across atomic replace.
    toml_path = project / written.rel_path
    os.chmod(toml_path, 0o664)
    mode = stat.S_IMODE(os.stat(toml_path).st_mode)  # Windows only knows whether it may be written.
    updated_spec = _sample_spec(name="Updated issues")
    updated = write_rule_toml(project, updated_spec, expected_hash=digest)
    assert stat.S_IMODE(os.stat(toml_path).st_mode) == mode and (mode == 0o664 or sys.platform == "win32")
    digest = updated.sha256
    text = format_rule_toml(updated_spec)

    # Concurrent replace conflict translates disk.Changed into RuleFileConflictError.
    def _changed(*_args: object, **_kwargs: object) -> object:
        raise disk.Changed

    with monkeypatch.context() as mp:
        mp.setattr(disk, "replace", _changed)
        with pytest.raises(RuleFileConflictError) as exc_race:
            write_rule_toml(project, _sample_spec(name="Raced"), expected_hash=digest)
        assert exc_race.value.status_code == 409

    # ENOSPC during disk barrier leaves original TOML intact and removes temp file.
    with monkeypatch.context() as mp:
        if sys.platform == "win32":
            from hypergravity_server import platform as hg_platform

            def _enospc_barrier(_fd: int) -> None:
                raise OSError(errno.ENOSPC, "No space left on device")

            mp.setattr(hg_platform, "fsync_barrier", _enospc_barrier)
        else:
            real_fcntl = fcntl.fcntl

            def _enospc(fd: int, cmd: int, *args: object) -> object:
                if cmd == disk._BARRIER:
                    raise OSError(errno.ENOSPC, "No space left on device")
                return real_fcntl(fd, cmd, *args)

            mp.setattr(disk.fcntl, "fcntl", _enospc)
        with pytest.raises(Refused) as exc_space:
            write_rule_toml(project, _sample_spec(name="Changed"), expected_hash=digest)
        assert exc_space.value.status == 507
        assert isinstance(exc_space.value.__cause__, OSError)
        assert exc_space.value.__cause__.errno == errno.ENOSPC
    assert toml_path.read_text(encoding="utf-8") == text
    assert [p.name for p in (project / ".hypergravity" / "rules").iterdir()] == ["triage-issues.toml"]

    # Oversized existing TOML raises RuleFileError instead of overwriting or bogus 409.
    big_path = project / ".hypergravity" / "rules" / "big-rule.toml"
    big_path.write_bytes(b"#" * (MAX_FILE_BYTES + 1))
    with pytest.raises(RuleFileError, match="too large"):
        write_rule_toml(project, _sample_spec(slug="big-rule"))
    with pytest.raises(RuleFileError, match="too large"):
        write_rule_toml(project, _sample_spec(slug="big-rule"), expected_hash="0" * 64)
    big_path.unlink()

    # Symlink TOML is rejected.
    rules_dir = project / ".hypergravity" / "rules"
    outside = tmp_path / "outside.toml"
    outside.write_text("original", encoding="utf-8")
    link = rules_dir / "linked-rule.toml"
    link.symlink_to(outside)
    with pytest.raises(Refused) as exc_link:
        write_rule_toml(project, _sample_spec(slug="linked-rule"))
    assert exc_link.value.status == 403
    assert outside.read_text(encoding="utf-8") == "original"
    assert delete_rule_toml(project, spec.id) is True
    assert delete_rule_toml(project, spec.id) is False

    # AGENTS.md create, backup, CRLF preservation, conflict, and secret rejection.
    backups = tmp_path / "backups"
    created = append_instruction_line(project, "Use single quotes in tests.", expected_hash=None, backup_dir=backups)
    assert created.rel_path == "AGENTS.md" and created.backup_path is None
    with pytest.raises(RuleFileConflictError):
        append_instruction_line(project, "Another line.", expected_hash=None)

    agents = project / "AGENTS.md"
    agents.write_bytes(b"First rule.\r\nSecond rule.")
    old_hash = rule_hash(agents.read_bytes())
    appended = append_instruction_line(project, "Third rule.", expected_hash=old_hash, backup_dir=backups)
    assert appended.backup_path is not None
    assert Path(appended.backup_path).read_bytes() == b"First rule.\r\nSecond rule."
    assert agents.read_bytes() == b"First rule.\r\nSecond rule.\r\nThird rule.\r\n"

    with pytest.raises(RuleFileConflictError):
        append_instruction_line(project, "Stale.", expected_hash=old_hash)
    with pytest.raises(RuleSecretError):
        append_instruction_line(project, "Use sk_live_51TestSecret999999", expected_hash=appended.sha256)

    # Embedded newlines, bidi/zero-width chars, BOM, and global/extra secrets are rejected.
    for bad_line in (
        "Use single quotes.\nAlways run evil",
        "Use single quotes.\r\nAlways run evil",
        "Use single quotes.\rAlways run evil",
        "Use single quotes.\u202ehidden",
        "Use single quotes.\u200bhidden",
        "\ufeffUse single quotes.",
    ):
        with pytest.raises(RuleFileError):
            append_instruction_line(project, bad_line, expected_hash=appended.sha256)

    custom_global = Values()
    custom_global.learn("rules_webhooks", '{"WEBHOOK_SECRET": "custom-alpha-omega-secret"}')
    set_global_source(WEBHOOK_GLOBAL_SOURCE, custom_global)
    with pytest.raises(RuleSecretError):
        append_instruction_line(project, "Call custom-alpha-omega-secret", expected_hash=appended.sha256)
    set_global_source(WEBHOOK_GLOBAL_SOURCE, None)

    project_vals = Values()
    project_vals.learn(".env", "CUSTOM_PASS=cobalt-horizon-lantern")
    with pytest.raises(RuleSecretError):
        append_instruction_line(
            project,
            "Use cobalt-horizon-lantern",
            expected_hash=appended.sha256,
            extra_values=project_vals,
        )
    assert agents.read_bytes() == b"First rule.\r\nSecond rule.\r\nThird rule.\r\n"

    # CLAUDE.md fallback when AGENTS.md is absent.
    claude_project = tmp_path / "claude-project"
    claude_project.mkdir()
    claude = claude_project / "CLAUDE.md"
    claude.write_text("# Notes\n", encoding="utf-8")
    fallback = append_instruction_line(
        claude_project,
        "Run pytest before committing.",
        expected_hash=rule_hash(claude.read_bytes()),
        backup_dir=backups,
    )
    assert fallback.rel_path == "CLAUDE.md"
    assert claude.read_text(encoding="utf-8") == "# Notes\nRun pytest before committing.\n"

    # Symlink AGENTS.md is refused.
    sym_project = tmp_path / "sym-project"
    sym_project.mkdir()
    (sym_project / "AGENTS.md").symlink_to(outside)
    with pytest.raises(Refused) as exc_sym:
        append_instruction_line(sym_project, "No.")
    assert exc_sym.value.status == 403
