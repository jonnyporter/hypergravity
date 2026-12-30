"""Tests for import store, scrubbing, FTS5 speed, SessionGone fallback, and HTTP routes."""

from __future__ import annotations

import asyncio
import json
import os
import re
import sqlite3
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest

from hypergravity_server import main, words
from hypergravity_server.agent import AgentRunner, ApprovalManager, QuestionManager, SessionBroadcaster
from hypergravity_server.agents.process import SessionGone
from hypergravity_server.agents.run import run_agent
from hypergravity_server.agents.turn import Ending
from hypergravity_server.config import (
    ServerConfig,
    decode_key,
    load_or_create_config,
    save_config,
)
from hypergravity_server.db import Database
from hypergravity_server.files.hiding import Values
from hypergravity_server.files.net import Nets, set_global_values
from hypergravity_server.imports import T3CODE_UNREADABLE_ERROR, store as store_mod
from hypergravity_server.imports.store import ImportStore, make_import_id
from hypergravity_server.models import ChatMessage
from hypergravity_server.rights import route_scopes
from office import make_repo, own_surroundings  # noqa: F401
from test_server import MockLMStudioClient
from tests.phone import DoorPhone, Keys
from tests.test_channel import free_socket

TOKEN = "import-test-token-0123456789abcdef"


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")


def _make_claude_session(
    home: Path,
    project: Path,
    *,
    session_id: str | None = None,
    title: str = "Fix retry backoff on 429",
    user_text: str = "Fix retry backoff on 429 in client.py",
    assistant_text: str = "Added exponential backoff with jitter.",
    updated_at: str = "2026-12-24T19:02:00Z",
) -> tuple[str, Path]:
    sid = session_id or str(uuid.uuid4())
    # The end is enough to tell them apart, and Windows has no room for more in a path of a test.
    encoded = re.sub(r"[/\\:]", "-", str(project))[-60:]
    path = home / ".claude" / "projects" / encoded / f"{sid}.jsonl"
    _write_jsonl(
        path,
        [
            {"type": "summary", "summary": title},
            {
                "type": "user",
                "cwd": str(project),
                "timestamp": "2026-12-24T19:00:00Z",
                "message": {"role": "user", "content": user_text},
            },
            {
                "type": "assistant",
                "timestamp": updated_at,
                "message": {
                    "role": "assistant",
                    "content": [
                        {"type": "tool_use", "name": "Edit", "input": {"file_path": str(project / "client.py")}},
                        {"type": "text", "text": assistant_text},
                    ],
                },
            },
        ],
    )
    return sid, path


def _make_codex_session(
    home: Path,
    project: Path,
    *,
    thread_id: str = "codex-thread-1",
    user_text: str = "Add cursor pagination to /events",
    assistant_text: str = "Added opaque cursor tokens.",
) -> Path:
    path = home / ".codex" / "sessions" / "2026" / "12" / "21" / "rollout-2026-12-21-abc.jsonl"
    _write_jsonl(
        path,
        [
            {
                "type": "session_meta",
                "timestamp": "2026-12-21T08:00:00Z",
                "payload": {"id": thread_id, "cwd": str(project)},
            },
            {
                "type": "response_item",
                "timestamp": "2026-12-21T08:02:00Z",
                "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": user_text}]},
            },
            {
                "type": "response_item",
                "timestamp": "2026-12-21T08:04:00Z",
                "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": assistant_text}]},
            },
        ],
    )
    return path


def _make_pi_session(home: Path, project: Path) -> Path:
    path = home / ".pi" / "agent" / "sessions" / "--harbor-api--" / "2026-12-18_pi.jsonl"
    _write_jsonl(
        path,
        [
            {"type": "session", "id": "pi-session-1", "cwd": str(project)},
            {"type": "session_info", "name": "Notes on webhook retries"},
            {
                "type": "message",
                "timestamp": 1766052000000,
                "message": {"role": "user", "content": [{"type": "text", "text": "Summarize webhook retry rules"}]},
            },
            {
                "type": "message",
                "timestamp": 1766052010000,
                "message": {"role": "assistant", "content": [{"type": "text", "text": "Retries back off three times."}]},
            },
        ],
    )
    return path


def _make_app(
    tmp_path: Path, *, listener: Any = None, config: ServerConfig | None = None
) -> tuple[Any, Database]:
    db = Database(tmp_path / "home" / "test.db")
    cfg = config or ServerConfig(token=TOKEN, default_workspace=str(tmp_path))
    app = main.create_app(
        config=cfg,
        db=db,
        lmstudio=MockLMStudioClient(),
        enable_mdns=False,
        enable_wormhole=False,
        network=listener,
    )
    return app, db


class _FakeDriver:
    def __init__(self, ref: str | None, *, raise_gone_once: bool = False, out_ref: str = "new-ref") -> None:
        self.ref = ref
        self._raise_gone_once = raise_gone_once
        self._out_ref = out_ref
        self.prompts: list[str] = []
        self.closed = False

    async def open(self) -> None:
        return None

    async def prompt(self, text: str, images: list[str]) -> Ending:
        self.prompts.append(text)
        if self._raise_gone_once:
            self._raise_gone_once = False
            raise SessionGone
        self.ref = self.ref or self._out_ref
        return Ending(outcome="completed")

    async def close(self) -> None:
        self.closed = True


class _FakeCatalog:
    def __init__(self, *, fail_first_resume: bool = False) -> None:
        self.fail_first_resume = fail_first_resume
        self.calls: list[tuple[str, str | None]] = []
        self.drivers: list[_FakeDriver] = []

    async def driver(self, agent_id: str, turn: Any, ref: str | None) -> _FakeDriver:
        self.calls.append((agent_id, ref))
        driver = _FakeDriver(ref, raise_gone_once=self.fail_first_resume and ref is not None)
        self.drivers.append(driver)
        return driver

    def recheck(self, agent_id: str) -> None:
        return None


async def test_import_scopes_and_no_scan_on_startup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_home = tmp_path / "fake-home"
    fake_home.mkdir()
    scan_calls = 0

    def spy_scan(*args: Any, **kwargs: Any) -> dict[str, Any]:
        nonlocal scan_calls
        scan_calls += 1
        return {}

    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(tmp_path / "home" / "config.json"))
    cfg = load_or_create_config()
    cfg.default_workspace = str(tmp_path)
    save_config(cfg)
    monkeypatch.setattr(store_mod, "scan_all_sources", spy_scan)
    listener = free_socket()
    port = listener.getsockname()[1]
    app, db = _make_app(tmp_path, listener=listener, config=cfg)
    expected_scopes = {
        ("GET", "/api/imports"): ["look"],
        ("POST", "/api/imports/scan"): ["mac_only"],
        ("POST", "/api/imports/{id}/continue"): ["all"],
        ("DELETE", "/api/imports/index"): ["mac_only"],
    }
    found_scopes = {
        (method, route.path): route_scopes(route)
        for route in app.routes
        for method in getattr(route, "methods", ())
        if (method, route.path) in expected_scopes
    }
    assert found_scopes == expected_scopes

    headers = {"Authorization": f"Bearer {cfg.token}"}
    async with (
        asyncio.timeout(20),
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)), base_url="http://mac") as mac,
    ):
        app.state.imports = ImportStore(db, home=fake_home)
        # Startup, listing sessions, and reading imports never trigger scanning.
        assert (await mac.get("/api/sessions", headers=headers)).status_code == 200
        initial = await mac.get("/api/imports", headers=headers)
        assert initial.status_code == 200
        assert initial.headers.get("cache-control") == "no-store"
        body = initial.json()
        assert body["total"] == 0
        assert body["scanned_at"] is None
        assert body["is_scanning"] is False
        assert body["groups"] == []
        assert [s["id"] for s in body["sources"]] == ["claude", "codex", "pi", "t3code"]
        assert scan_calls == 0

        # Unauthenticated calls are rejected.
        assert (await mac.get("/api/imports")).status_code == 401

        # Paired device with `look` can GET /api/imports but cannot scan, clear, or continue.
        book = app.state.devices
        look_phone = await DoorPhone.connect(
            Keys(decode_key(book.public_key), decode_key(book.invite(rights="look"))), port
        )
        assert (await look_phone.get("/api/imports")).status == 200
        assert (await look_phone.request("POST", "/api/imports/scan")).status == 403
        assert (await look_phone.request("DELETE", "/api/imports/index")).status == 403
        assert (await look_phone.request("POST", "/api/imports/imp_missing/continue")).status == 403
        await look_phone.leave()

        # Paired device with `all` can reach continue (404 missing) but not mac_only routes.
        all_phone = await DoorPhone.connect(
            Keys(decode_key(book.public_key), decode_key(book.invite(rights="all"))), port
        )
        assert (await all_phone.get("/api/imports")).status == 200
        scan_reply = await all_phone.request("POST", "/api/imports/scan")
        assert scan_reply.status == 403
        assert scan_reply.json() == {"detail": words.MAC_ONLY}
        clear_reply = await all_phone.request("DELETE", "/api/imports/index")
        assert clear_reply.status == 403
        assert clear_reply.json() == {"detail": words.MAC_ONLY}
        cont_reply = await all_phone.request("POST", "/api/imports/imp_missing/continue")
        assert cont_reply.status == 404
        await all_phone.leave()
        assert scan_calls == 0


async def test_scan_dedupe_continue_native_summary_and_clear(tmp_path: Path) -> None:
    fake_home = tmp_path / "fake-home"
    project = tmp_path / "harbor-api"
    project.mkdir()
    claude_id, claude_path = _make_claude_session(fake_home, project)
    _make_codex_session(fake_home, project)
    _make_pi_session(fake_home, project)
    t3_db = fake_home / ".t3" / "userdata" / "state.sqlite"
    t3_db.parent.mkdir(parents=True)
    t3_db.write_bytes(b"not-a-valid-sqlite-header")

    app, db = _make_app(tmp_path)
    headers = {"Authorization": f"Bearer {TOKEN}"}
    async with (
        asyncio.timeout(20),
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)), base_url="http://mac") as mac,
    ):
        app.state.imports = ImportStore(db, home=fake_home)
        scan = await mac.post("/api/imports/scan", headers=headers)
        assert scan.status_code == 200
        scan_body = scan.json()
        assert scan_body["total"] == 3
        assert scan_body["indexed"] == 3
        by_src = {s["id"]: s for s in scan_body["sources"]}
        assert by_src["claude"]["count"] == 1
        assert by_src["codex"]["count"] == 1
        assert by_src["pi"]["count"] == 1
        assert by_src["t3code"]["count"] == 0
        assert by_src["t3code"]["error"] == T3CODE_UNREADABLE_ERROR

        # Incremental rescan skips unchanged files and keeps counts stable.
        rescan = await mac.post("/api/imports/scan", headers=headers)
        assert rescan.status_code == 200
        assert rescan.json()["indexed"] == 0
        assert rescan.json()["total"] == 3

        # Direct UNIQUE(source, source_id) check on imported_conversations.
        conn = sqlite3.connect(db.db_path)
        try:
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    """
                    INSERT INTO imported_conversations (
                        id, source, source_id, project, title, updated_at,
                        message_count, resume_kind, summary, excerpt,
                        source_path, source_mtime_ns, source_size
                    ) VALUES (?, 'claude', ?, ?, 'dup', '2026-12-24T19:02:00Z', 1, 'native', '', '', ?, 0, 0)
                    """,
                    ("imp_dup", claude_id, str(project), str(claude_path)),
                )
        finally:
            conn.close()

        listed = await mac.get("/api/imports", headers=headers)
        assert listed.status_code == 200
        groups = listed.json()["groups"]
        assert len(groups) == 1
        assert groups[0]["name"] == "harbor-api"
        items_by_src = {item["source"]: item for item in groups[0]["items"]}
        claude_item = items_by_src["claude"]
        pi_item = items_by_src["pi"]
        assert claude_item["resume_kind"] == "native"
        assert pi_item["resume_kind"] == "summary"
        assert "excerpt" not in claude_item

        # Concurrent continues never create duplicate sessions and store summary even for native resume.
        first_res, second_res = await asyncio.gather(
            mac.post(f"/api/imports/{claude_item['id']}/continue", headers=headers),
            mac.post(f"/api/imports/{claude_item['id']}/continue", headers=headers),
        )
        assert first_res.status_code == 200 and second_res.status_code == 200
        first_body, second_body = first_res.json(), second_res.json()
        assert first_body["session"]["id"] == second_body["session"]["id"]
        assert sorted([first_body["already_existed"], second_body["already_existed"]]) == [False, True]
        session_id = first_body["session"]["id"]
        assert first_body["resume_kind"] == "native"
        assert first_body["imported_from"] == f"claude:{claude_id}"

        ref, seen = await db.get_agent_ref(session_id, "claude")
        assert (ref, seen) == (claude_id, None)
        imp_from, imp_summary, imp_source_path = await db.get_imported_context(session_id)
        assert imp_from == f"claude:{claude_id}"
        assert imp_summary and len(imp_summary) <= 1200
        assert "client.py" in imp_summary
        assert imp_source_path == claude_path.as_uri()

        # Partial unique index rejects duplicate live imported_from, allows after soft-delete.
        with pytest.raises(sqlite3.IntegrityError):
            await db.create_session(
                title="Dup",
                workspace_path=str(project),
                model_id="default",
                imported_from=f"claude:{claude_id}",
            )
        await db.add_message(
            ChatMessage(
                id="s1-msg",
                session_id=session_id,
                role="user",
                content="Keep this message",
                created_at="2026-12-26T00:00:01Z",
            )
        )
        await db.soft_delete_session(session_id, "2026-12-26T00:00:00Z")
        recreated = await db.create_session(
            title="Recreated",
            workspace_path=str(project),
            model_id="default",
            imported_from=f"claude:{claude_id}",
        )
        assert recreated.id != session_id

        # Undo-delete during a re-continued import restores S1 without HTTP 500 or data loss.
        undone = await mac.post(f"/api/sessions/{session_id}/undo-delete", headers=headers)
        assert undone.status_code == 200
        assert undone.json()["id"] == session_id
        s1_ctx = await db.get_imported_context(session_id)
        s2_ctx = await db.get_imported_context(recreated.id)
        assert s1_ctx[0] is None
        assert s1_ctx[1] == imp_summary
        assert s1_ctx[2] == imp_source_path
        assert s2_ctx[0] == f"claude:{claude_id}"
        assert len(await db.list_messages(session_id)) == 1

        # Missing external file returns 404 with can_start_with_summary, then succeeds with use_summary.
        pi_path = Path(pi_item["source_path"])
        pi_path.unlink()
        missing = await mac.post(f"/api/imports/{pi_item['id']}/continue", headers=headers)
        assert missing.status_code == 404
        assert missing.json()["can_start_with_summary"] is True
        fallback = await mac.post(
            f"/api/imports/{pi_item['id']}/continue",
            headers=headers,
            json={"use_summary": True},
        )
        assert fallback.status_code == 200
        assert fallback.json()["resume_kind"] == "summary"
        pi_sid = fallback.json()["session"]["id"]
        assert await db.get_agent_ref(pi_sid, "local") == (None, None)

        # Clear index removes cached imports and FTS rows while leaving sessions and files intact.
        cleared = await mac.delete("/api/imports/index", headers=headers)
        assert cleared.status_code == 200
        assert cleared.json() == {"cleared": True, "removed": 3}
        after_clear = await mac.get("/api/imports", headers=headers)
        assert after_clear.json()["total"] == 0
        assert after_clear.json()["groups"] == []
        assert claude_path.exists()
        assert await db.get_session(recreated.id) is not None


async def test_scrubbing_rotation_tcc_volumes_timeout_and_global_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Only macOS protects these, but what is left out there is left out on every system that says so.
    monkeypatch.setattr(store_mod, "_BLOCKED_TCC_NAMES", ("Desktop", "Documents", "Downloads"))
    fake_home = tmp_path / "fake-home"
    project = tmp_path / "secure-proj"
    project.mkdir()
    secret_old = "cobalt-meadow-cipher"
    secret_rotated = "amber-harbor-quartz"
    secret_global = "saffron-ridge-token"
    secret_tcc = "velvet-cedar-secret"
    (project / ".env").write_text(f"API_KEY={secret_old}\n", encoding="utf-8")

    _make_claude_session(
        fake_home,
        project,
        title=f"Debug with {secret_old}",
        user_text=f"Old key {secret_old} and later rotated {secret_rotated} and tracker {secret_global}",
        assistant_text=f"Saw {secret_old} and retry backoff.",
    )

    desktop_proj = fake_home / "Desktop" / "private-app"
    docs_proj = fake_home / "Documents" / "tax-app"
    downloads_proj = fake_home / "Downloads" / "dump-app"
    volume_proj = Path("/Volumes/UnmountedShare/big-repo")
    for folder in (desktop_proj, docs_proj, downloads_proj):
        folder.mkdir(parents=True)
        (folder / ".env").write_text(f"TCC_KEY={secret_tcc}\n", encoding="utf-8")
        _make_claude_session(
            fake_home,
            folder,
            title=f"Notes for {folder.name}",
            user_text=f"Talked about {secret_tcc}",
        )
    _make_claude_session(fake_home, volume_proj, title="Notes on volume", user_text="Volume task")

    scanned_roots: list[str] = []
    real_files_with_keys = store_mod.files_with_keys

    async def spy_files_with_keys(root: str) -> Any:
        scanned_roots.append(root)
        return await real_files_with_keys(root)

    monkeypatch.setattr(store_mod, "files_with_keys", spy_files_with_keys)
    # Nets.out_of must never be called with an unknown session_id by ImportStore.
    def fail_nets_out_of(self: Any, session_id: str, thing: Any, key: str = "") -> Any:
        raise AssertionError(f"Nets.out_of called with {session_id!r}")

    monkeypatch.setattr(Nets, "out_of", fail_nets_out_of)

    db = Database(tmp_path / "home" / "test.db")
    await db.init()
    store = ImportStore(db, home=fake_home)

    # Global secret added before scan is stripped before storage.
    shared = Values()
    shared.learn("hosts", f"TRACKER_TOKEN={secret_global}")
    set_global_values(shared)
    try:
        await store.scan()
        conn = sqlite3.connect(db.db_path)
        try:
            raw_rows = conn.execute("SELECT title, summary, excerpt FROM imported_conversations").fetchall()
            fts_rows = conn.execute("SELECT project, title, excerpt FROM import_search").fetchall()
        finally:
            conn.close()
        blob = json.dumps(raw_rows + fts_rows)
        assert secret_old not in blob
        assert secret_global not in blob
        assert secret_tcc in blob
        assert "(hidden: TCC_KEY)" not in blob
        assert not any(
            part in root for root in scanned_roots for part in ("/Desktop", "/Documents", "/Downloads", "/Volumes")
        )

        # Rotate a new secret into .env AFTER scan; query-time re-scrub hides it and drops oracle matches.
        env_path = project / ".env"
        old_st = env_path.stat()
        env_path.write_text(f"API_KEY={secret_old}\nROTATED_KEY={secret_rotated}\n", encoding="utf-8")
        os.utime(env_path, ns=(old_st.st_mtime_ns + 5_000_000, old_st.st_mtime_ns + 5_000_000))

        normal = await store.list_imports(q="retry")
        assert normal["total"] == 1
        item = normal["groups"][0]["items"][0]
        assert secret_rotated not in item["summary"]
        assert "(hidden: ROTATED_KEY)" in item["summary"]

        oracle = await store.list_imports(q=secret_rotated)
        assert oracle["total"] == 0
        assert oracle["groups"] == []

        # Slow files_with_keys on a Git repo hits the 1.5s cap cleanly without failing scan.
        slow_repo = make_repo(tmp_path / "slow-repo")
        _make_claude_session(fake_home, slow_repo, title="Slow repo task", user_text="Wait check")

        async def slow_scan(root: str) -> Any:
            await asyncio.sleep(5.0)
            raise AssertionError("should have timed out")

        monkeypatch.setattr(store_mod, "_ENV_SCAN_TIMEOUT_S", 0.25)
        monkeypatch.setattr(store_mod, "files_with_keys", slow_scan)
        started = time.monotonic()
        res = await store.scan()
        elapsed = time.monotonic() - started
        assert res["total"] >= 5
        assert elapsed < 2.0
    finally:
        set_global_values(None)

    # Non-Git walk stops at _NON_GIT_WALK_LIMIT instead of walking 50,000 files.
    monkeypatch.setattr(store_mod, "_NON_GIT_WALK_LIMIT", 25)
    monkeypatch.setattr(store_mod, "_ENV_SCAN_TIMEOUT_S", 1.5)
    many_dir = tmp_path / "non-git-many"
    many_dir.mkdir()
    (many_dir / ".env").write_text("TOP_KEY=nonGitSecret9988\n", encoding="utf-8")
    for idx in range(60):
        (many_dir / f"file_{idx:03d}.txt").write_text("x", encoding="utf-8")
    found, _, complete = store_mod._walk_non_git_env_files(
        os.path.realpath(many_dir), (), time.monotonic() + 1.5
    )
    assert complete is False
    assert ".env" in found


async def test_fts5_5000_items_under_30ms(tmp_path: Path) -> None:
    db = Database(tmp_path / "home" / "fts.db")
    await db.init()
    store = ImportStore(db, home=tmp_path / "empty-home")

    # Seed 5,000 conversations directly into SQLite + FTS5 using synthetic absent project paths.
    conn = sqlite3.connect(db.db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        for i in range(5000):
            source = ("claude", "codex", "pi", "t3code")[i % 4]
            source_id = f"src-{i:05d}"
            imp_id = make_import_id(source, source_id)
            proj = f"/nonexistent/hg-bench/project-{i % 25}"
            needle = "exponential backoff retry loop" if i % 10 == 0 else "cursor pagination layout"
            title = f"Task {i}: café {needle}" if i % 20 == 0 else f"Task {i}: {needle}"
            excerpt = f"Discussed {needle} in module_{i % 50}.py with clean tests."
            updated = f"2026-12-{(i % 28) + 1:02d}T12:{i % 60:02d}:00Z"
            conn.execute(
                """
                INSERT INTO imported_conversations (
                    id, source, source_id, project, title, updated_at,
                    message_count, resume_kind, summary, excerpt,
                    source_path, source_mtime_ns, source_size
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    imp_id, source, source_id, proj, title, updated,
                    12, "native", f"Summary for task {i}.", excerpt,
                    f"/nonexistent/{source}/{source_id}.jsonl", i, 100,
                ),
            )
            cur = conn.execute(
                "INSERT INTO import_search (import_id, project, title, excerpt) VALUES (?, ?, ?, ?)",
                (imp_id, proj, title, excerpt),
            )
            conn.execute(
                "INSERT INTO import_search_map (import_id, fts_rowid) VALUES (?, ?)",
                (imp_id, int(cur.lastrowid)),
            )
        conn.execute("COMMIT")
    finally:
        conn.close()

    # Warm query, then measure prefix search across 5,000 items.
    await store.list_imports(q="back", limit=50)
    started = time.perf_counter()
    res = await store.list_imports(q="back", limit=50)
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    assert res["total"] == 500
    assert sum(len(g["items"]) for g in res["groups"]) == 50
    assert elapsed_ms < 30.0, f"5,000-item FTS5 query took {elapsed_ms:.1f} ms"

    # Diacritics folding and source filtering work, and hostile FTS syntax stays safe.
    diacritic = await store.list_imports(q="cafe", source="claude", limit=50)
    assert diacritic["total"] > 0
    assert all(item["source"] == "claude" for g in diacritic["groups"] for item in g["items"])
    hostile = await store.list_imports(q='OR "foo:bar" * ()', limit=50)
    assert hostile["total"] == 0
    assert hostile["groups"] == []


async def test_run_agent_session_gone_injects_summary_and_copy_skips_claude_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = tmp_path / "fake-home"
    repo = make_repo(tmp_path / "repo")
    secret = "cedar-lantern-badge"
    (repo / ".env").write_text(f"RUN_KEY={secret}\n", encoding="utf-8")
    claude_id, claude_path = _make_claude_session(fake_home, repo)

    db = Database(tmp_path / "home" / "run.db")
    await db.init()
    catalog = _FakeCatalog(fail_first_resume=True)
    runner = AgentRunner(
        db=db,
        lmstudio=MockLMStudioClient(),
        broadcaster=SessionBroadcaster(),
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    runner.agents = catalog  # type: ignore[assignment]

    # 1. Native imported Claude session: SessionGone injects scrubbed summary + file:// link.
    summary = f"First prompt: Fix retry backoff.\nAssistant: Patched client.py with {secret}."
    source_uri = claude_path.as_uri()
    native_session = await db.create_session(
        title="Fix retry backoff",
        workspace_path=str(repo),
        agent_id="claude",
        model_id="default",
        imported_from=f"claude:{claude_id}",
        imported_summary=summary,
        imported_source_path=source_uri,
        agent_refs={"claude": {"ref": claude_id, "seen": None}},
    )
    await db.add_message(
        ChatMessage(id="u1", session_id=native_session.id, role="user", content="Keep going", created_at="2026-12-26T00:00:00Z")
    )
    await run_agent(runner, native_session, "run-1")
    assert catalog.calls == [("claude", claude_id), ("claude", None)]
    fallback_prompt = catalog.drivers[1].prompts[0]
    assert "Fix retry backoff." in fallback_prompt
    assert source_uri in fallback_prompt
    assert secret not in fallback_prompt
    assert "(hidden: RUN_KEY)" in fallback_prompt
    assert "Keep going" in fallback_prompt

    # 2. When earlier local messages exist, SessionGone uses catching_up instead of re-injecting summary.
    catalog_hist = _FakeCatalog(fail_first_resume=True)
    runner.agents = catalog_hist  # type: ignore[assignment]
    hist_session = await db.create_session(
        title="With local turns",
        workspace_path=str(repo),
        agent_id="claude",
        model_id="default",
        imported_from="claude:other-uuid",
        imported_summary="OLD_IMPORTED_SUMMARY",
        imported_source_path=source_uri,
        agent_refs={"claude": {"ref": "other-uuid", "seen": None}},
    )
    await db.add_message(
        ChatMessage(id="h1", session_id=hist_session.id, role="user", content="Earlier local turn", created_at="2026-12-26T00:00:00Z")
    )
    await db.add_message(
        ChatMessage(id="h2", session_id=hist_session.id, role="user", content="Latest turn", created_at="2026-12-26T00:00:01Z")
    )
    await run_agent(runner, hist_session, "run-2")
    assert "Earlier local turn" in catalog_hist.drivers[1].prompts[0]
    assert "OLD_IMPORTED_SUMMARY" not in catalog_hist.drivers[1].prompts[0]

    # 3. Copy mode skips Claude --resume even if an imported Claude ref is stored.
    catalog_copy = _FakeCatalog(fail_first_resume=False)
    runner.agents = catalog_copy  # type: ignore[assignment]
    copy_dir = tmp_path / "repo-copy"
    copy_dir.mkdir()
    copy_session = await db.create_session(
        title="Copy mode",
        workspace_path=str(copy_dir),
        copy_of=str(repo),
        agent_id="claude",
        model_id="default",
        imported_from=f"claude:copy-{claude_id}",
        imported_summary="Copy summary text.",
        imported_source_path=source_uri,
        agent_refs={"claude": {"ref": f"copy-{claude_id}", "seen": None}},
    )
    await db.add_message(
        ChatMessage(id="c1", session_id=copy_session.id, role="user", content="Work in copy", created_at="2026-12-26T00:00:00Z")
    )
    await run_agent(runner, copy_session, "run-3")
    assert catalog_copy.calls == [("claude", None)]
    assert "Copy summary text." in catalog_copy.drivers[0].prompts[0]
    assert source_uri in catalog_copy.drivers[0].prompts[0]

    # 4. Normal non-imported Claude session in copy mode still passes its own ref.
    catalog_normal = _FakeCatalog(fail_first_resume=False)
    runner.agents = catalog_normal  # type: ignore[assignment]
    normal_copy = await db.create_session(
        title="Normal copy",
        workspace_path=str(copy_dir),
        copy_of=str(repo),
        agent_id="claude",
        model_id="default",
        agent_refs={"claude": {"ref": "own-copy-ref", "seen": "prev"}},
    )
    await db.add_message(
        ChatMessage(id="n1", session_id=normal_copy.id, role="user", content="Continue own copy", created_at="2026-12-26T00:00:00Z")
    )
    await run_agent(runner, normal_copy, "run-4")
    assert catalog_normal.calls == [("claude", "own-copy-ref")]

    # 5. End-to-end POST /api/imports/{id}/continue with own_copy=True skips Claude native ref.
    app, app_db = _make_app(tmp_path)
    headers = {"Authorization": f"Bearer {TOKEN}"}
    async with (
        asyncio.timeout(20),
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)), base_url="http://mac") as mac,
    ):
        app.state.imports = ImportStore(app_db, home=fake_home)
        await mac.post("/api/imports/scan", headers=headers)
        listed = (await mac.get("/api/imports", headers=headers)).json()
        imp_id = listed["groups"][0]["items"][0]["id"]
        cont = await mac.post(
            f"/api/imports/{imp_id}/continue",
            headers=headers,
            json={"own_copy": True},
        )
        assert cont.status_code == 200
        body = cont.json()
        assert body["resume_kind"] == "summary"
        assert body["session"]["copy_of"] == str(repo)
        assert await app_db.get_agent_ref(body["session"]["id"], "claude") == (None, None)


async def test_git_subdir_and_case_insensitive_exclusions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Only macOS protects these, but what is left out there is left out on every system that says so.
    monkeypatch.setattr(store_mod, "_BLOCKED_TCC_NAMES", ("Desktop", "Documents", "Downloads"))
    fake_home = tmp_path / "fake-home"
    monorepo = make_repo(tmp_path / "monorepo")
    sub_app = monorepo / "apps" / "web"
    sub_app.mkdir(parents=True)
    root_secret = "indigo-quartz-cipher"
    (monorepo / ".env").write_text(f"MONOREPO_KEY={root_secret}\n", encoding="utf-8")
    _make_claude_session(
        fake_home,
        sub_app,
        title="Web app task",
        user_text=f"Check config value {root_secret}",
        assistant_text="Updated webpack settings.",
    )

    scanned_roots: list[str] = []
    real_files_with_keys = store_mod.files_with_keys

    async def spy_files_with_keys(root: str) -> Any:
        scanned_roots.append(root)
        return await real_files_with_keys(root)

    monkeypatch.setattr(store_mod, "files_with_keys", spy_files_with_keys)

    if sys.platform == "darwin":
        lc_desktop = fake_home / "desktop" / "lc-private"
        lc_desktop.mkdir(parents=True)
        (lc_desktop / ".env").write_text("LC_TCC_KEY=linen-harbor-secret\n", encoding="utf-8")
        _make_claude_session(fake_home, lc_desktop, title="Lowercase desktop", user_text="Talked about linen-harbor-secret")
        _make_claude_session(fake_home, Path("/volumes/UnmountedShare/lc-repo"), title="Lowercase volume", user_text="Volume")

    db = Database(tmp_path / "home" / "subdir.db")
    await db.init()
    store = ImportStore(db, home=fake_home)
    await store.scan()

    conn = sqlite3.connect(db.db_path)
    try:
        rows = conn.execute("SELECT title, summary, excerpt FROM imported_conversations").fetchall()
        fts_rows = conn.execute("SELECT project, title, excerpt FROM import_search").fetchall()
    finally:
        conn.close()
    blob = json.dumps(rows + fts_rows)
    assert root_secret not in blob
    assert "(hidden: MONOREPO_KEY)" in blob
    if sys.platform == "darwin":
        assert "linen-harbor-secret" in blob
        assert "(hidden: LC_TCC_KEY)" not in blob
        assert not any(
            part in root.casefold()
            for root in scanned_roots
            for part in ("/desktop", "/documents", "/downloads", "/volumes")
        )


async def test_rotation_reindex_cap_and_incomplete_dir_recheck(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = tmp_path / "fake-home"
    project = tmp_path / "bulk-proj"
    project.mkdir()
    rotated = "coral-harbor-prism"
    global_rotated = "pearl-canyon-badge"
    for idx in range(15):
        _make_claude_session(
            fake_home,
            project,
            session_id=str(uuid.uuid4()),
            title=f"Bulk task {idx}",
            user_text=f"Check retry item {idx} with {rotated} and {global_rotated}",
            assistant_text="Done.",
            updated_at=f"2026-12-{10 + (idx % 15):02d}T10:00:00Z",
        )

    db = Database(tmp_path / "home" / "bulk.db")
    await db.init()
    store = ImportStore(db, home=fake_home)
    await store.scan()

    # Rotate secret into .env AFTER scan; limit=1 must reindex and return total=0 (no oracle leak).
    (project / ".env").write_text(f"ROTATED_BULK_KEY={rotated}\n", encoding="utf-8")
    hidden_res = await store.list_imports(q=rotated, limit=1)
    assert hidden_res["total"] == 0
    assert hidden_res["groups"] == []

    # Verify global_values rotation hits _MAX_FILTER_BATCHES cap safely without leaking counts.
    shared = Values()
    shared.learn("hosts", f"GLOBAL_KEY={global_rotated}")
    set_global_values(shared)
    try:
        capped = await store.list_imports(q=global_rotated, limit=1)
        assert capped["total"] == 0
        assert capped["groups"] == []
    finally:
        set_global_values(None)

    # Verify non-Git incomplete scan rechecks periodically once _INCOMPLETE_RECHECK_S expires.
    deep_proj = tmp_path / "deep-non-git"
    deep_env = deep_proj / "a" / "b" / "c" / "d" / "e" / ".env"
    deep_secret = "ochre-summit-token"
    deep_env.parent.mkdir(parents=True)
    _make_claude_session(
        fake_home,
        deep_proj,
        title="Deep project task",
        user_text=f"Deep value {deep_secret}",
        assistant_text="Checked deep.",
    )
    await store.scan()
    deep_key = os.path.realpath(deep_proj)
    assert store._projects[deep_key].dirs_complete is False
    assert store._projects[deep_key].checked_at > 0.0

    deep_env.write_text(f"DEEP_KEY={deep_secret}\n", encoding="utf-8")
    monkeypatch.setattr(store_mod, "_INCOMPLETE_RECHECK_S", 0.0)
    monkeypatch.setattr(store_mod, "_NON_GIT_MAX_DEPTH", 8)
    refreshed = await store.list_imports(q="Deep project")
    assert refreshed["total"] == 1
    assert deep_secret not in refreshed["groups"][0]["items"][0]["summary"]
    assert "(hidden: DEEP_KEY)" in refreshed["groups"][0]["items"][0]["summary"]


async def test_failed_first_turn_keeps_summary_and_copy_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = tmp_path / "fake-home"
    repo = make_repo(tmp_path / "cleanup-repo")
    claude_id, claude_path = _make_claude_session(fake_home, repo)
    source_uri = claude_path.as_uri()

    db = Database(tmp_path / "home" / "retry.db")
    await db.init()

    # 1. Failed first turn in summary/copy mode retains summary & file:// link on retry.
    session = await db.create_session(
        title="Summary retry",
        workspace_path=str(repo),
        agent_id="claude",
        model_id="default",
        imported_from=f"claude:{claude_id}",
        imported_summary="Retryable summary text.",
        imported_source_path=source_uri,
    )
    await db.add_message(
        ChatMessage(id="m1", session_id=session.id, role="user", content="Fix the bug", created_at="2026-12-26T00:00:00Z")
    )
    # Empty assistant placeholder from a stopped/failed attempt must not suppress retry injection.
    await db.add_message(
        ChatMessage(id="a0", session_id=session.id, role="assistant", content="", created_at="2026-12-26T00:00:01Z")
    )
    await db.add_message(
        ChatMessage(id="m2", session_id=session.id, role="user", content="Try again", created_at="2026-12-26T00:00:02Z")
    )
    catalog = _FakeCatalog(fail_first_resume=False)
    runner = AgentRunner(
        db=db,
        lmstudio=MockLMStudioClient(),
        broadcaster=SessionBroadcaster(),
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    runner.agents = catalog  # type: ignore[assignment]
    await run_agent(runner, session, "run-retry")
    assert "Retryable summary text." in catalog.drivers[0].prompts[0]
    assert source_uri in catalog.drivers[0].prompts[0]

    # Once a real assistant reply exists, the next turn does not re-inject the summary.
    await db.add_message(
        ChatMessage(id="a1", session_id=session.id, role="assistant", content="Fixed it.", created_at="2026-12-26T00:00:03Z")
    )
    await db.add_message(
        ChatMessage(id="m3", session_id=session.id, role="user", content="Add a test", created_at="2026-12-26T00:00:04Z")
    )
    catalog_next = _FakeCatalog(fail_first_resume=False)
    runner.agents = catalog_next  # type: ignore[assignment]
    await run_agent(runner, session, "run-after-reply")
    assert "Retryable summary text." not in catalog_next.drivers[0].prompts[0]

    # 2. continue_import(own_copy=True) cleans up worktree on non-IntegrityError failures.
    cleanup_id, _ = _make_claude_session(fake_home, repo, title="Cleanup copy task")
    store = ImportStore(db, home=fake_home)
    await store.scan()
    imp_id = make_import_id("claude", cleanup_id)
    created_copies: list[str] = []
    real_make_copy = store_mod.make_copy

    async def spy_make_copy(folder: str, session_id: str) -> str:
        made = await real_make_copy(folder, session_id)
        created_copies.append(made)
        return made

    monkeypatch.setattr(store_mod, "make_copy", spy_make_copy)

    async def broken_model(_: str) -> str:
        raise RuntimeError("model lookup failed")

    with pytest.raises(RuntimeError, match="model lookup failed"):
        await store.continue_import(
            imp_id,
            default_workspace=str(tmp_path),
            model_for_agent=broken_model,
            own_copy=True,
        )
    assert len(created_copies) == 1
    assert not Path(created_copies[0]).exists()

    async def ok_model(_: str) -> str:
        return "default"

    async def locked_create(**kwargs: Any) -> Any:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(db, "create_session", locked_create)
    with pytest.raises(sqlite3.OperationalError, match="database is locked"):
        await store.continue_import(
            imp_id,
            default_workspace=str(tmp_path),
            model_for_agent=ok_model,
            own_copy=True,
        )
    assert len(created_copies) == 2
    assert not Path(created_copies[1]).exists()
