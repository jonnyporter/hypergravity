"""Tests for terminal database tables, phone allow_terminal rules, project trust fields, and words."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from hypergravity_server import devices as devices_module
from hypergravity_server import words
from hypergravity_server.config import (
    ConfigError,
    ServerConfig,
    decode_key,
    encode_key,
    load_or_create_config,
)
from hypergravity_server.db import Database
from hypergravity_server.devices import Devices
from hypergravity_server.files.hiding import Values
from hypergravity_server.files.net import Nets
from hypergravity_server.noise import public
from hypergravity_server.projects import Project, Projects
from tests.phone import Keys


class _Visit:
    def __init__(self, book: Devices, address: str = "192.168.1.20") -> None:
        self.book, self.address, self.device, self.ended = book, address, "", False

    def end(self) -> None:
        self.ended = True
        self.book.gone(self)


def _pair(book: Devices, *, rights: str = "all", **about: Any) -> tuple[Keys, _Visit]:
    keys = Keys(decode_key(book.public_key), decode_key(book.invite(rights=rights)))
    greeting = keys.greet()
    guest = book.meet(greeting.hello)
    greeting.finish(guest.answer)
    visit = _Visit(book)
    book.welcome(guest, {"name": "Phone", **about}, visit)
    return keys, visit


def _reconnect(book: Devices, keys: Keys, **about: Any) -> _Visit:
    greeting = keys.greet()
    guest = book.meet(greeting.hello)
    greeting.finish(guest.answer)
    visit = _Visit(book)
    book.welcome(guest, {"name": "Phone", **about}, visit)
    return visit


def _table_columns(db_path: Path, table: str) -> list[str]:
    with sqlite3.connect(str(db_path)) as conn:
        return [str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})").fetchall()]


async def test_terminal_tables_and_settled_tip_migration(tmp_path: Path) -> None:
    db_path = tmp_path / "hypergravity.db"
    db = Database(db_path)
    await db.init()

    assert _table_columns(db_path, "terminals") == [
        "id",
        "session_id",
        "cwd",
        "title",
        "cols",
        "rows",
        "status",
        "exit_code",
        "log_path",
        "created_at",
        "updated_at",
    ]
    assert _table_columns(db_path, "running_actions") == [
        "id",
        "project",
        "session_id",
        "folder",
        "action_id",
        "name",
        "command",
        "preview_url",
        "pid",
        "started_at",
        "created_at",
    ]
    assert _table_columns(db_path, "copy_setup_runs") == [
        "copy_path",
        "session_id",
        "state",
        "step",
        "line",
        "missing_json",
        "settled_tip",
        "terminal_id",
        "updated_at",
    ]

    # Upgrading an older copy_setup_runs table preserves existing rows while adding settled_tip.
    old_path = tmp_path / "old.db"
    with sqlite3.connect(str(old_path)) as conn:
        conn.execute(
            """
            CREATE TABLE copy_setup_runs (
                copy_path TEXT PRIMARY KEY,
                session_id TEXT NOT NULL DEFAULT '',
                state TEXT NOT NULL DEFAULT 'idle',
                step TEXT,
                line TEXT NOT NULL DEFAULT '',
                missing_json TEXT NOT NULL DEFAULT '[]',
                terminal_id TEXT,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            INSERT INTO copy_setup_runs
                (copy_path, session_id, state, step, line, missing_json, terminal_id, updated_at)
            VALUES ('/tmp/copy-1', 's1', 'failed', 'pnpm', 'Setup failed', '["missing pnpm"]', 't1', '2026-01-01T00:00:00Z')
            """
        )
        conn.commit()

    old_db = Database(old_path)
    await old_db.init()
    migrated = await old_db.get_copy_setup_run("/tmp/copy-1")
    assert migrated is not None
    assert migrated.session_id == "s1"
    assert migrated.missing == ["missing pnpm"]
    assert migrated.settled_tip is None
    assert migrated.terminal_id == "t1"


async def test_terminals_running_actions_and_setup_runs_crud_and_scrubbing(tmp_path: Path) -> None:
    db = Database(tmp_path / "hg.db")
    await db.init()
    env_secret = "super-env-value-987654"
    global_secret = "globalonlysecretval"
    seen_sids: list[str] = []

    def fake_without_values(sid: str, text: str, key: str = "") -> str:
        seen_sids.append(sid)
        return text.replace(env_secret, "(hidden: API_KEY)").replace(
            global_secret, "(hidden: GLOBAL_KEY)"
        )

    db.without_values = fake_without_values

    # Terminals CRUD and update semantics (including exit_code=0 and explicit None).
    t1 = await db.save_terminal(
        id="t1",
        session_id="s1",
        cwd="/tmp/copy-a",
        title=f"zsh {env_secret}",
        cols=100,
        rows=30,
        log_path="/tmp/logs/t1.log",
        created_at="2026-01-01T00:00:01Z",
    )
    assert seen_sids[-1] == "s1"
    await db.save_terminal(
        id="t2",
        session_id="s1",
        cwd="/tmp/copy-a",
        title="dev",
        log_path="/tmp/logs/t2.log",
        created_at="2026-01-01T00:00:02Z",
    )
    await db.save_terminal(
        id="t3",
        session_id="s2",
        cwd="/tmp/copy-b",
        title="test",
        log_path="/tmp/logs/t3.log",
        created_at="2026-01-01T00:00:03Z",
    )
    assert env_secret not in t1.title
    assert [row.id for row in await db.list_terminals("s1")] == ["t1", "t2"]
    assert [row.id for row in await db.list_terminals()] == ["t1", "t2", "t3"]

    updated = await db.update_terminal(
        "t1",
        title=f"token=sk_live_abcdefghijkl123456 {env_secret}",
        cols=120,
        rows=40,
        status="exited",
        exit_code=0,
    )
    assert seen_sids[-1] == "s1"
    assert updated is not None
    assert updated.exit_code == 0
    assert updated.status == "exited"
    assert (updated.cols, updated.rows) == (120, 40)
    assert "sk_live_abcdefghijkl123456" not in updated.title
    assert env_secret not in updated.title

    unchanged_exit = await db.update_terminal("t1", status="closed")
    assert unchanged_exit is not None and unchanged_exit.exit_code == 0
    cleared_exit = await db.update_terminal("t1", exit_code=None)
    assert cleared_exit is not None and cleared_exit.exit_code is None
    assert await db.update_terminal("missing", status="exited") is None
    assert await db.delete_terminal("t3") is True
    assert await db.delete_terminal("t3") is False
    assert await db.delete_session_terminals("s1") == 2
    assert await db.list_terminals() == []

    # Running actions CRUD, secret scrubbing, and (pid, started_at) deletion.
    a1 = await db.save_running_action(
        id="a1",
        project="/proj/a",
        session_id="s1",
        folder="/tmp/copy-a",
        action_id="dev",
        name="Dev",
        command=f"KEY={env_secret} pnpm dev",
        preview_url="http://localhost:5173",
        pid=4242,
        started_at="2026-01-01T00:01:00Z",
        created_at="2026-01-01T00:01:00Z",
    )
    assert seen_sids[-3:] == ["s1", "s1", "s1"]
    seen_sids.clear()
    await db.save_running_action(
        id="a2",
        project="/proj/a",
        session_id=None,
        folder="/proj/a",
        action_id="api",
        name=f"API {global_secret}",
        command=f"API_KEY=sk_live_1234567890abcdef {global_secret} python3 app.py",
        preview_url="http://localhost:8000/?token=my_custom_secret_tok&x-api-key=secret_1234567890_ab&tab=1",
        pid=4242,
        started_at="2026-01-01T00:02:00Z",
        created_at="2026-01-01T00:02:00Z",
    )
    assert seen_sids == ["", "", ""]
    assert env_secret not in a1.command
    assert a1.preview_url == "http://localhost:5173"
    a2 = await db.get_running_action("a2")
    assert a2 is not None
    assert a2.session_id is None
    assert global_secret not in a2.name
    assert global_secret not in a2.command
    assert "sk_live_1234567890abcdef" not in a2.command
    assert "my_custom_secret_tok" not in (a2.preview_url or "")
    assert "secret_1234567890_ab" not in (a2.preview_url or "")
    assert "tab=1" in (a2.preview_url or "")

    a_user = await db.save_running_action(
        id="a3",
        project="/proj/a",
        session_id=None,
        folder="/proj/a",
        action_id="web",
        name="Web",
        command="pnpm dev",
        preview_url="http://user:plainpass@localhost:8001/",
        pid=4243,
        started_at="2026-01-01T00:02:30Z",
        created_at="2026-01-01T00:02:30Z",
    )
    assert "plainpass" not in (a_user.preview_url or "")
    assert await db.delete_running_action("a3") is True

    # Upsert updates mutable columns while preserving created_at.
    a1_again = await db.save_running_action(
        id="a1",
        project="/proj/a",
        session_id="s1",
        folder="/tmp/copy-a",
        action_id="dev",
        name="Dev Server",
        command="pnpm dev",
        preview_url="http://localhost:5174",
        pid=5000,
        started_at="2026-01-01T00:03:00Z",
        created_at="2026-01-01T00:09:00Z",
    )
    assert a1_again.created_at == "2026-01-01T00:01:00Z"
    assert (a1_again.name, a1_again.pid) == ("Dev Server", 5000)

    assert [row.id for row in await db.list_running_actions("/proj/a")] == ["a1", "a2"]
    assert [row.id for row in await db.list_running_actions(session_id="s1")] == ["a1"]
    assert await db.delete_running_action_by_pid(4242, "2026-01-01T00:01:00Z") == 0
    assert await db.delete_running_action_by_pid(4242, "2026-01-01T00:02:00Z") == 1
    assert await db.delete_running_action("a1") is True
    assert await db.list_running_actions() == []

    # Copy setup runs CRUD, latest-for-session lookup, settled_tip preservation, and scrubbing.
    r1 = await db.save_copy_setup_run(
        copy_path="/tmp/copy-1",
        session_id="s1",
        state="failed",
        step="pnpm",
        line=f"Setup failed: {env_secret}",
        missing=["missing pnpm", "TOKEN=sk_live_1234567890abcdef"],
        terminal_id="t1",
        updated_at="2026-01-01T00:01:00Z",
    )
    assert env_secret not in r1.line
    assert "sk_live_1234567890abcdef" not in r1.missing[1]
    r2 = await db.save_copy_setup_run(
        copy_path="/tmp/copy-2",
        session_id="s1",
        state="ready",
        updated_at="2026-01-01T00:02:00Z",
    )
    latest = await db.get_copy_setup_run_for_session("s1")
    assert latest is not None and latest.copy_path == r2.copy_path

    # set_copy_settled_tip preserves failure details and updated_at, and fills an empty session_id.
    tipped = await db.set_copy_settled_tip("/tmp/copy-1", "deadbeef", session_id="s1")
    assert tipped.settled_tip == "deadbeef"
    assert tipped.updated_at == "2026-01-01T00:01:00Z"
    assert (tipped.state, tipped.step, tipped.missing, tipped.terminal_id) == (
        "failed",
        "pnpm",
        r1.missing,
        "t1",
    )
    latest_after_tip = await db.get_copy_setup_run_for_session("s1")
    assert latest_after_tip is not None and latest_after_tip.copy_path == r2.copy_path

    # save_copy_setup_run preserves settled_tip when omitted and clears it only when explicitly None.
    resaved = await db.save_copy_setup_run(
        copy_path="/tmp/copy-1",
        session_id="s1",
        state="failed",
        step="pnpm",
        line="Still failed",
        updated_at="2026-01-01T00:01:30Z",
    )
    assert resaved.settled_tip == "deadbeef"
    cleared = await db.save_copy_setup_run(
        copy_path="/tmp/copy-1",
        session_id="s1",
        state="ready",
        settled_tip=None,
        updated_at="2026-01-01T00:01:45Z",
    )
    assert cleared.settled_tip is None

    # Global secret scrubbing applies even when session_id is empty, and empty session_id gets filled on tip update.
    seen_sids.clear()
    orphan = await db.save_copy_setup_run(
        copy_path="/tmp/copy-orphan",
        session_id="",
        state="failed",
        step=global_secret,
        line=f"Failed: {global_secret}",
        missing=[global_secret],
    )
    assert seen_sids == ["", "", ""]
    assert global_secret not in (orphan.step or "")
    assert global_secret not in orphan.line
    assert global_secret not in orphan.missing[0]
    assert await db.get_copy_setup_run_for_session("") is None
    filled = await db.set_copy_settled_tip("/tmp/copy-orphan", "feedface", session_id="s9")
    assert filled.session_id == "s9"
    assert filled.settled_tip == "feedface"

    # Re-saving without session_id preserves an existing non-empty session_id and scrubs under it.
    seen_sids.clear()
    kept_session = await db.save_copy_setup_run(
        copy_path="/tmp/copy-orphan",
        state="ready",
        step="done",
        line=f"Ready {env_secret}",
    )
    assert kept_session.session_id == "s9"
    assert seen_sids == ["s9", "s9"]
    assert env_secret not in kept_session.line
    reloaded_s9 = await db.get_copy_setup_run_for_session("s9")
    assert reloaded_s9 is not None and reloaded_s9.copy_path == "/tmp/copy-orphan"

    fresh_tip = await db.set_copy_settled_tip("/tmp/copy-new", "cafebabe", session_id="s3")
    assert fresh_tip.state == "ready"
    assert fresh_tip.settled_tip == "cafebabe"
    assert fresh_tip.session_id == "s3"
    assert await db.delete_copy_setup_run("/tmp/copy-1") is True
    assert await db.get_copy_setup_run("/tmp/copy-1") is None


async def test_project_env_scrubbing_with_real_nets_and_missing_sessions(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    proj_secret = "correcthorsebatterystaple"
    (proj / ".env").write_text(f"MY_SERVICE_PASS={proj_secret}\n", encoding="utf-8")

    proj_other = tmp_path / "other"
    proj_other.mkdir()
    other_secret = "anotherplainsecretphrase"
    (proj_other / ".env").write_text(f"OTHER_SERVICE_PASS={other_secret}\n", encoding="utf-8")

    global_secret = "globalonlysecretphrase"
    global_values = Values()
    global_values.learn(".env", f"GLOBAL_PASS={global_secret}\n")
    nets = Nets(shared=global_values)
    await nets.begin("s_with_net", str(proj_other))

    db_path = tmp_path / "nets.db"
    db = Database(db_path)
    await db.init()
    db.without_values = nets.out_of

    # session_id=None running_action still scrubs project .env and global secrets.
    action = await db.save_running_action(
        id="a1",
        project=str(proj),
        session_id=None,
        folder=str(proj),
        action_id="dev",
        name=f"Dev {proj_secret}",
        command=f"tool --flag {proj_secret} {global_secret}",
        preview_url=f"http://localhost:5173/{proj_secret}?extra={global_secret}",
        pid=1234,
        started_at="2026-01-01T00:00:00Z",
    )
    for field in (action.name, action.command, action.preview_url or ""):
        assert proj_secret not in field
        assert global_secret not in field

    # session_id="" copy_setup_run still scrubs project .env and global secrets.
    setup = await db.save_copy_setup_run(
        copy_path=str(proj),
        session_id="",
        state="failed",
        step=proj_secret,
        line=f"Setup failed: {proj_secret} {global_secret}",
        missing=[proj_secret, global_secret],
    )
    for field in (setup.step or "", setup.line, *setup.missing):
        assert proj_secret not in field
        assert global_secret not in field

    # Terminal saved and updated before nets.begin() still scrubs project .env and global secrets.
    term = await db.save_terminal(
        id="t_uninit",
        session_id="s_without_net",
        cwd=str(proj),
        title=f"tool --flag {proj_secret} {global_secret}",
        log_path="/tmp/logs/t_uninit.log",
    )
    assert proj_secret not in term.title and global_secret not in term.title
    updated = await db.update_terminal(
        "t_uninit",
        title=f"again {proj_secret} {global_secret}",
    )
    assert updated is not None
    assert proj_secret not in updated.title and global_secret not in updated.title

    # Initialized session net scrubs secrets even when cwd no longer exists on disk.
    net_term = await db.save_terminal(
        id="t_with_net",
        session_id="s_with_net",
        cwd=str(tmp_path / "missing-cwd"),
        title=f"run {other_secret} {global_secret}",
        log_path="/tmp/logs/t_with_net.log",
    )
    assert other_secret not in net_term.title and global_secret not in net_term.title

    # Optional explicit scrub callable runs alongside global scrubbing on all writers.
    custom = "customunlistedsecretvalue"
    custom_scrub = lambda text: text.replace(custom, "(hidden: CUSTOM)")
    ct = await db.save_terminal(
        id="t_custom",
        session_id="s_without_net",
        cwd=str(tmp_path / "missing-cwd"),
        title=f"{custom} {global_secret}",
        log_path="/tmp/logs/t_custom.log",
        scrub=custom_scrub,
    )
    assert custom not in ct.title and global_secret not in ct.title
    cu = await db.update_terminal("t_custom", title=f"u {custom} {global_secret}", scrub=custom_scrub)
    assert cu is not None and custom not in cu.title and global_secret not in cu.title
    ca = await db.save_running_action(
        id="a_custom",
        project=str(tmp_path / "missing-proj"),
        session_id=None,
        folder=str(tmp_path / "missing-proj"),
        action_id="dev",
        name=custom,
        command=f"{custom} {global_secret}",
        preview_url=f"http://localhost:8000/{custom}",
        pid=2222,
        started_at="2026-01-01T00:00:00Z",
        scrub=custom_scrub,
    )
    assert custom not in ca.name and custom not in ca.command and custom not in (ca.preview_url or "")
    assert global_secret not in ca.command
    cs = await db.save_copy_setup_run(
        copy_path=str(tmp_path / "missing-copy"),
        session_id="",
        state="failed",
        step=custom,
        line=f"{custom} {global_secret}",
        missing=[custom],
        scrub=custom_scrub,
    )
    assert custom not in (cs.step or "") and custom not in cs.line and custom not in cs.missing[0]
    assert global_secret not in cs.line

    # Verify stored SQLite rows contain none of the raw secrets.
    with sqlite3.connect(str(db_path)) as conn:
        dump = "\n".join(
            str(row)
            for table in ("terminals", "running_actions", "copy_setup_runs")
            for row in conn.execute(f"SELECT * FROM {table}").fetchall()
        )
    for raw in (proj_secret, other_secret, global_secret, custom):
        assert raw not in dump


async def test_url_secret_scrubbing_cases(tmp_path: Path) -> None:
    db = Database(tmp_path / "urls.db")
    await db.init()

    cases = [
        (
            "http://localhost:8000/?authorization=Bearer%20mysecret&tab=1",
            "http://localhost:8000/?authorization=...&tab=1",
        ),
        (
            "http://localhost:8000/?X-Amz-Signature=0123456789abcdef&tab=1",
            "http://localhost:8000/?X-Amz-Signature=...&tab=1",
        ),
        (
            "http://localhost:8000/?jwt=eyJhbGciOiJIUzI1NiJ9&tab=1",
            "http://localhost:8000/?jwt=...&tab=1",
        ),
        (
            "http://localhost:8000/?credential=mysecret&tab=1",
            "http://localhost:8000/?credential=...&tab=1",
        ),
        (
            "http://localhost:8000/?passphrase=mysecret&tab=1",
            "http://localhost:8000/?passphrase=...&tab=1",
        ),
        (
            "http://localhost:8000/?oauth_verifier=mysecret&tab=1",
            "http://localhost:8000/?oauth_verifier=...&tab=1",
        ),
        (
            "http://localhost:8000/?token=abc)def&tab=1",
            "http://localhost:8000/?token=...&tab=1",
        ),
        (
            "http://user:pa@ss@localhost:8001/",
            "http://user:...@localhost:8001/",
        ),
    ]
    for idx, (raw_url, expected) in enumerate(cases):
        row = await db.save_running_action(
            id=f"u{idx}",
            project="/proj/u",
            session_id=None,
            folder="/proj/u",
            action_id="web",
            name="Web",
            command="pnpm dev",
            preview_url=raw_url,
            pid=3000 + idx,
            started_at="2026-01-01T00:00:00Z",
        )
        assert row.preview_url == expected, raw_url

    # Free-form prose keeps closing ')' for markdown-wrapped URLs.
    prose = await db.save_running_action(
        id="prose",
        project="/proj/u",
        session_id=None,
        folder="/proj/u",
        action_id="web",
        name="Web",
        command="See (http://localhost:8000/?token=abc123)",
        preview_url=None,
        pid=3999,
        started_at="2026-01-01T00:00:00Z",
    )
    assert prose.command == "See (http://localhost:8000/?token=...)"


async def test_delete_session_removes_only_its_copy_setup_runs(tmp_path: Path) -> None:
    db = Database(tmp_path / "del.db")
    await db.init()
    await db.create_session(session_id="s1", title="One", workspace_path="/tmp/c1", model_id="m")
    await db.create_session(session_id="s2", title="Two", workspace_path="/tmp/c2", model_id="m")

    await db.save_copy_setup_run(copy_path="/tmp/c1", session_id="s1", state="failed", line="missing pnpm")
    await db.save_copy_setup_run(copy_path="/tmp/c2", session_id="s2", state="ready")
    await db.save_copy_setup_run(copy_path="/tmp/orphan", session_id="", state="ready")
    await db.save_terminal(id="t1", session_id="s1", cwd="/tmp/c1", title="zsh", log_path="/tmp/t1.log")
    await db.save_running_action(
        id="a1",
        project="/proj/a",
        session_id="s1",
        folder="/tmp/c1",
        action_id="dev",
        name="Dev",
        command="pnpm dev",
        pid=5100,
        started_at="2026-01-01T00:00:00Z",
    )

    assert await db.delete_session("s2", only_deleted=True) is False
    assert await db.get_copy_setup_run("/tmp/c2") is not None

    assert await db.delete_session("s1") is True
    assert await db.get_copy_setup_run("/tmp/c1") is None
    assert await db.get_copy_setup_run_for_session("s1") is None
    assert await db.get_copy_setup_run("/tmp/c2") is not None
    assert await db.get_copy_setup_run("/tmp/orphan") is not None
    # Detached running_actions stay until stopped, and terminals wait for log cleanup.
    assert await db.get_running_action("a1") is not None
    assert await db.get_terminal("t1") is not None


async def test_project_trust_and_default_env_mode_fields(tmp_path: Path) -> None:
    empty = Project()
    assert empty.approved_actions == {}
    assert empty.approved_layout == {}
    assert empty.default_env_mode is None

    db = Database(tmp_path / "projects.db")
    await db.init()
    await db.save_project("/proj/legacy", json.dumps({"lands_by": "pull_request"}))
    projects = Projects(db)
    await projects.start()
    legacy = projects.of("/proj/legacy")
    assert legacy.lands_by == "pull_request"
    assert legacy.approved_actions == {}
    assert legacy.approved_layout == {}
    assert legacy.default_env_mode is None

    await projects.change(
        "/proj/app",
        approved_actions={"dev": "a" * 64},
        approved_layout={"create": "b" * 64, "remove": "c" * 64},
        default_env_mode="folder",
    )
    reloaded = Projects(db)
    await reloaded.start()
    app_proj = reloaded.of("/proj/app")
    assert app_proj.approved_actions == {"dev": "a" * 64}
    assert app_proj.approved_layout == {"create": "b" * 64, "remove": "c" * 64}
    assert app_proj.default_env_mode == "folder"

    await reloaded.change("/proj/app", default_env_mode="copy")
    assert reloaded.of("/proj/app").default_env_mode == "copy"

    # Defaults are omitted when persisted.
    await reloaded.change("/proj/plain", lands_by="pull_request")
    saved_plain = json.loads((await db.load_projects())["/proj/plain"])
    assert "approved_actions" not in saved_plain
    assert "approved_layout" not in saved_plain
    assert "default_env_mode" not in saved_plain

    with pytest.raises(ValidationError):
        Project.model_validate({"default_env_mode": "worktree"})


def test_config_allow_terminal_default_and_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_path = tmp_path / "config.json"
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(cfg_path))
    config = load_or_create_config(cfg_path)
    book = Devices(config)
    keys = Keys(decode_key(book.public_key), decode_key(book.invite()))
    legacy_record = {
        "key": encode_key(public(keys.own)),
        "secret": encode_key(keys.secret),
        "name": "Old Phone",
        "model": "iPhone",
        "app": "2",
        "paired_at": "2026-01-01T00:00:00Z",
        "last_seen": "2026-01-01T00:00:00Z",
    }
    raw = json.loads(cfg_path.read_text())
    raw["devices"] = {keys.id: legacy_record}
    before = json.dumps(raw, indent=2) + "\n"
    cfg_path.write_text(before)

    loaded = load_or_create_config(cfg_path)
    assert loaded.devices[keys.id]["allow_terminal"] is False
    assert cfg_path.read_text() == before
    assert Devices(loaded).allows_terminal(keys.id) is False
    assert Devices(loaded).summary()[0]["allow_terminal"] is False

    for bad_value in ("true", 1, None):
        damaged = json.loads(before)
        damaged["devices"][keys.id]["allow_terminal"] = bad_value
        damaged_text = json.dumps(damaged)
        cfg_path.write_text(damaged_text)
        with pytest.raises(ConfigError):
            load_or_create_config(cfg_path)
        assert cfg_path.read_text() == damaged_text


def test_device_allow_terminal_lifecycle_and_rights_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_path = tmp_path / "config.json"
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(cfg_path))
    config: ServerConfig = load_or_create_config(cfg_path)
    book = Devices(config)
    revoked: list[str] = []
    changed: list[str] = []
    book.on_terminal_revoke = revoked.append
    book.on_change = changed.append

    # Newly paired phones start with allow_terminal=False even if client claims True.
    keys, visit = _pair(book, rights="all", allow_terminal=True)
    assert config.devices[keys.id]["allow_terminal"] is False
    assert book.allows_terminal(keys.id) is False
    assert book.summary()[0]["allow_terminal"] is False

    # Missing device and invalid types fail cleanly.
    assert book.set_allow_terminal("missing", True) is None
    with pytest.raises(ValueError):
        book.set_allow_terminal(keys.id, "yes")  # type: ignore[arg-type]

    # Enabling terminal access persists and survives reload and reconnect.
    enabled = book.set_allow_terminal(keys.id, True)
    assert enabled is not None and enabled["allow_terminal"] is True
    assert book.allows_terminal(keys.id) is True
    assert config.devices[keys.id]["allow_terminal"] is True
    assert changed == [keys.id]
    assert revoked == []
    assert load_or_create_config(cfg_path).devices[keys.id]["allow_terminal"] is True
    visit.end()
    visit = _reconnect(book, keys)
    assert book.allows_terminal(keys.id) is True

    # Turning off fires on_terminal_revoke without disconnecting the paired phone.
    disabled = book.set_allow_terminal(keys.id, False)
    assert disabled is not None and disabled["allow_terminal"] is False
    assert visit.ended is False
    assert revoked == [keys.id]
    assert changed == [keys.id, keys.id]

    # Disk failure during toggle leaves memory and callbacks unchanged.
    real_update = devices_module.update_saved_config

    def fail_write(_: dict[str, Any]) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(devices_module, "update_saved_config", fail_write)
    with pytest.raises(OSError):
        book.set_allow_terminal(keys.id, True)
    assert book.allows_terminal(keys.id) is False
    assert len(changed) == 2
    monkeypatch.setattr(devices_module, "update_saved_config", real_update)

    # Re-enable, verify set_rights("all") preserves allow_terminal=True with no revoke callback.
    revoked.clear()
    changed.clear()
    book.set_allow_terminal(keys.id, True)
    changed.clear()
    kept = book.set_rights(keys.id, "all")
    assert kept is not None and kept["allow_terminal"] is True
    assert config.devices[keys.id]["allow_terminal"] is True
    assert book.allows_terminal(keys.id) is True
    assert load_or_create_config(cfg_path).devices[keys.id]["allow_terminal"] is True
    assert revoked == []
    assert changed == []

    # Downgrade rights below "all": terminal access clears and stays off on re-upgrade.
    revoked.clear()
    changed.clear()
    downgraded = book.set_rights(keys.id, "answer")
    assert downgraded is not None
    assert downgraded["rights"] == "answer"
    assert downgraded["allow_terminal"] is False
    assert config.devices[keys.id]["allow_terminal"] is False
    assert visit.ended is True
    assert revoked == [keys.id]
    assert load_or_create_config(cfg_path).devices[keys.id]["allow_terminal"] is False

    # Cannot enable terminal access while rights are below "all".
    with pytest.raises(ValueError):
        book.set_allow_terminal(keys.id, True)
    assert config.devices[keys.id]["allow_terminal"] is False

    upgraded = book.set_rights(keys.id, "all")
    assert upgraded is not None and upgraded["allow_terminal"] is False
    assert book.allows_terminal(keys.id) is False

    # In-memory tampered entries fail closed unless allow_terminal is True and rights == "all".
    for bad_rights in ("look", "answer", "mac_only", None):
        config.devices[keys.id]["allow_terminal"] = True
        config.devices[keys.id]["rights"] = bad_rights
        assert book.allows_terminal(keys.id) is False
        assert book.summary()[0]["allow_terminal"] is False
    # Upgrading or repairing stale allow_terminal=True from non-"all" rights clears it instead of granting access.
    for stale_rights in ("look", "answer", "invalid", None):
        config.devices[keys.id]["allow_terminal"] = True
        config.devices[keys.id]["rights"] = stale_rights
        repaired = book.set_rights(keys.id, "all")
        assert repaired is not None and repaired["allow_terminal"] is False
        assert config.devices[keys.id]["allow_terminal"] is False
        assert book.allows_terminal(keys.id) is False

    config.devices[keys.id]["rights"] = "all"
    for bad_flag in ("true", 1, None):
        config.devices[keys.id]["allow_terminal"] = bad_flag
        assert book.allows_terminal(keys.id) is False
        assert book.summary()[0]["allow_terminal"] is False

    # Integer 1/0 must not compare equal to bool True/False when persisting updates.
    config.devices[keys.id]["allow_terminal"] = 1
    repaired_true = book.set_allow_terminal(keys.id, True)
    assert repaired_true is not None and repaired_true["allow_terminal"] is True
    assert config.devices[keys.id]["allow_terminal"] is True
    assert load_or_create_config(cfg_path).devices[keys.id]["allow_terminal"] is True

    config.devices[keys.id]["allow_terminal"] = 0
    revoked.clear()
    changed.clear()
    repaired_false = book.set_allow_terminal(keys.id, False)
    assert repaired_false is not None and repaired_false["allow_terminal"] is False
    assert config.devices[keys.id]["allow_terminal"] is False
    assert load_or_create_config(cfg_path).devices[keys.id]["allow_terminal"] is False
    assert revoked == []
    assert changed == []

    config.devices[keys.id]["allow_terminal"] = 1
    repaired_via_rights = book.set_rights(keys.id, "all")
    assert repaired_via_rights is not None and repaired_via_rights["allow_terminal"] is False
    assert config.devices[keys.id]["allow_terminal"] is False
    assert load_or_create_config(cfg_path).devices[keys.id]["allow_terminal"] is False

    config.devices[keys.id]["allow_terminal"] = 0
    visit = _reconnect(book, keys)
    assert config.devices[keys.id]["allow_terminal"] is False
    assert load_or_create_config(cfg_path).devices[keys.id]["allow_terminal"] is False
    visit.end()

    # Reconnecting when rights are below "all" clears and persists a stale allow_terminal=True flag.
    config.devices[keys.id]["rights"] = "look"
    config.devices[keys.id]["allow_terminal"] = True
    visit = _reconnect(book, keys)
    assert config.devices[keys.id]["allow_terminal"] is False
    assert book.allows_terminal(keys.id) is False
    assert load_or_create_config(cfg_path).devices[keys.id]["allow_terminal"] is False
    visit.end()
    config.devices[keys.id]["rights"] = "all"

    # Removing a device with terminal access fires on_terminal_revoke.
    config.devices[keys.id]["allow_terminal"] = True
    revoked.clear()
    assert book.remove(keys.id) is True
    assert revoked == [keys.id]


def test_terminal_helper_words() -> None:
    expected = {
        words.TERMINAL_NOT_ALLOWED: ("Terminal access isn’t enabled for this phone.", 56),
        words.TOO_MANY_TERMINALS: ("At most 12 terminals can run in one session. Close one first.", 72),
        words.SPARSE_NEEDS_NEWER_GIT: ("Sparse patterns need Git 2.35 or newer", 48),
        words.BAD_T3_JSON: ("t3.json couldn’t be read. Fix it before adding an action.", 64),
        words.ENGINE_UNAVAILABLE: ("Can’t check running programs right now. Try again shortly.", 64),
    }
    for actual, (text, max_len) in expected.items():
        assert actual == text
        assert len(actual) <= max_len
        assert "\u2014" not in actual
        assert "!" not in actual
