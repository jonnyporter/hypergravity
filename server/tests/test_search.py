"""Full-text search (FTS5): diacritics, operators, offsets, backfill, benchmark, and .env scrubbing."""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
import time
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from office import make_repo, own_surroundings  # noqa: F401
from test_server import MockLMStudioClient, _receive_until

from hypergravity_server import git_work, main
from hypergravity_server import search as search_mod
from hypergravity_server.config import ServerConfig
from hypergravity_server.db import Database, KeptKey, utc_now
from hypergravity_server.files import env
from hypergravity_server.lmstudio import LMStudioClient, StreamEvent
from hypergravity_server.models import ChatMessage, PlanStep, WorkRequest
from hypergravity_server.projects import ChosenCheck
from hypergravity_server.work import CheckResult, Facts, OtherWork, WorkRecord

KEY = "test-key-of-some-length"
SECRET = "s3cr3tPass9"


def _make_app(
    tmp_path: Path,
    db_path: Path | None = None,
    lmstudio: LMStudioClient | None = None,
) -> Any:
    return main.create_app(
        config=ServerConfig(token=KEY, default_workspace=str(tmp_path)),
        db=Database(db_path or (tmp_path / "home" / "test.db")),
        lmstudio=lmstudio or LMStudioClient(base_url="http://127.0.0.1:9"),
        enable_mdns=False,
        enable_wormhole=False,
    )


def _utf16_slice(text: str, at: list[int]) -> str:
    start, length = at
    encoded = text.encode("utf-16-le")
    return encoded[start * 2 : (start + length) * 2].decode("utf-16-le")


def _fts_count(db_path: Path, needle: str) -> int:
    conn = sqlite3.connect(db_path)
    try:
        escaped = needle.replace('"', '""')
        row = conn.execute(
            "SELECT COUNT(*) FROM search_index WHERE search_index MATCH ?",
            (f'"{escaped}"*',),
        ).fetchone()
        return int(row[0]) if row else 0
    finally:
        conn.close()


async def _wait_for_indexing(app: Any, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while app.state.search.is_indexing and time.monotonic() < deadline:
        await asyncio.sleep(0.02)
    assert not app.state.search.is_indexing


def _create_legacy_db(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE sessions (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            workspace_path TEXT NOT NULL,
            model_id TEXT NOT NULL,
            reasoning_effort TEXT NOT NULL DEFAULT 'medium',
            agent_mode TEXT NOT NULL DEFAULT 'agent',
            sandbox_policy TEXT NOT NULL DEFAULT 'workspace',
            context_length INTEGER NOT NULL DEFAULT 32768,
            auto_approve INTEGER NOT NULL DEFAULT 0,
            plan_steps_json TEXT NOT NULL DEFAULT '[]',
            current_focus TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE messages (
            id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL DEFAULT '',
            reasoning_content TEXT,
            thinking_seconds REAL,
            image_data_urls_json TEXT NOT NULL DEFAULT '[]',
            tool_calls_json TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL,
            seq INTEGER NOT NULL,
            asked_json TEXT,
            instructions_json TEXT,
            by_hand_json TEXT,
            FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
        );
        """
    )
    conn.commit()
    conn.close()


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(_make_app(tmp_path)) as test_client:
        test_client.headers["Authorization"] = f"Bearer {KEY}"
        yield test_client


def test_diacritics_and_utf16_offsets(client: TestClient, tmp_path: Path) -> None:
    made = client.post(
        "/api/sessions",
        json={"title": "🚀 Café auth", "workspace_path": str(tmp_path)},
    ).json()
    sid = made["id"]
    db: Database = client.app.state.db  # type: ignore[attr-defined]
    assert client.portal is not None

    async def seed() -> None:
        await db.add_message(
            ChatMessage(
                id="m-nfd",
                session_id=sid,
                role="assistant",
                content="🚀 Updated re\u0301sume\u0301 parser",
                created_at=utc_now(),
            )
        )

    client.portal.call(seed)

    resp = client.get("/api/sessions/search", params={"q": "cafe"})
    assert resp.status_code == 200
    assert resp.headers["cache-control"] == "no-store"
    body = resp.json()
    assert body["is_indexing"] is False
    assert body["has_more"] is False
    assert len(body["results"]) == 1
    hit = body["results"][0]
    assert hit["session"]["id"] == sid
    assert hit["match"]["in"] == "title"
    assert hit["match"]["message_id"] is None
    assert _utf16_slice(hit["match"]["text"], hit["match"]["at"]) == "Café"

    msg_hit = client.get("/api/sessions/search", params={"q": "resume"}).json()["results"][0]
    assert msg_hit["match"]["in"] == "message"
    assert msg_hit["match"]["message_id"] == "m-nfd"
    assert msg_hit["match"]["at"] == [11, 8]
    assert _utf16_slice(msg_hit["match"]["text"], msg_hit["match"]["at"]) == "re\u0301sume\u0301"


def test_fts_operators_are_literal_and_safe(client: TestClient, tmp_path: Path) -> None:
    s1 = client.post(
        "/api/sessions",
        json={"title": "Alpha", "workspace_path": str(tmp_path)},
    ).json()["id"]
    s2 = client.post(
        "/api/sessions",
        json={"title": "Beta", "workspace_path": str(tmp_path)},
    ).json()["id"]
    db: Database = client.app.state.db  # type: ignore[attr-defined]
    assert client.portal is not None

    async def seed() -> None:
        await db.add_message(
            ChatMessage(
                id="m1",
                session_id=s1,
                role="assistant",
                content="Checked title:secret and foo NOT bar (alpha) NEAR beta",
                created_at=utc_now(),
            )
        )
        await db.add_message(
            ChatMessage(
                id="m2",
                session_id=s2,
                role="assistant",
                content="Ordinary note without keywords",
                created_at=utc_now(),
            )
        )

    client.portal.call(seed)

    for bad in ("", "   ", "---", "***", '"""', "()", "###"):
        resp = client.get("/api/sessions/search", params={"q": bad})
        assert resp.status_code == 200, bad
        assert resp.json()["results"] == [], bad

    for query in ("NOT", "OR", "AND", "NEAR", "title:secret", '(alpha)', 'foo"bar', "-bar"):
        resp = client.get("/api/sessions/search", params={"q": query})
        assert resp.status_code == 200, query

    # `title:secret` is quoted, not treated as an FTS column filter.
    secret_hits = client.get("/api/sessions/search", params={"q": "title:secret"}).json()["results"]
    assert [r["session"]["id"] for r in secret_hits] == [s1]
    assert secret_hits[0]["match"]["in"] == "message"

    # `alpha OR beta` treats `OR` as a literal token, so s1 (which lacks `OR`) does not match.
    or_hits = client.get("/api/sessions/search", params={"q": "alpha OR beta"}).json()["results"]
    assert or_hits == []

    # `alpha NOT beta` treats `NOT` as a literal token, not exclusion.
    not_hits = client.get("/api/sessions/search", params={"q": "alpha NOT beta"}).json()["results"]
    assert [r["session"]["id"] for r in not_hits] == [s1]


def test_branch_file_pr_archived_offsets_and_filters(
    client: TestClient, tmp_path: Path
) -> None:
    proj_a = (tmp_path / "harbor-api").resolve()
    proj_b = (tmp_path / "other-app").resolve()
    proj_a.mkdir()
    proj_b.mkdir()
    s1 = client.post(
        "/api/sessions",
        json={"title": "Rate limits", "workspace_path": str(proj_a)},
    ).json()["id"]
    s2 = client.post(
        "/api/sessions",
        json={"title": "Old draft", "workspace_path": str(proj_a)},
    ).json()["id"]
    s3 = client.post(
        "/api/sessions",
        json={"title": "Other project", "workspace_path": str(proj_b)},
    ).json()["id"]
    db: Database = client.app.state.db  # type: ignore[attr-defined]
    assert client.portal is not None

    async def seed() -> None:
        record = WorkRecord(
            folder=str(proj_a),
            project=str(proj_a),
            target="main",
            touched=["src/🚀/router.ts", ".env", "sub/.env.local"],
            facts=Facts(branch="🚀-hyg/rate-limits", target="main", paths=["src/🚀/router.ts"]),
            request=WorkRequest(number=214, url="https://github.com/org/repo/pull/214"),
        )
        await db.save_work(s1, record.model_dump_json(exclude_defaults=True))
        await db.add_message(
            ChatMessage(
                id="m-arch",
                session_id=s2,
                role="assistant",
                content="🚀 Archived backoff note in router.ts",
                created_at=utc_now(),
            )
        )
        await db.add_message(
            ChatMessage(
                id="m-tool",
                session_id=s1,
                role="tool",
                content="rawtoolneedle should not be indexed",
                created_at=utc_now(),
            )
        )
        await db.add_message(
            ChatMessage(
                id="m-img",
                session_id=s1,
                role="user",
                content="Clean message",
                image_data_urls=["data:image/png;base64,imageneedle"],
                created_at=utc_now(),
            )
        )
        await db.add_kept_keys(
            [
                KeptKey(
                    id="kk-1",
                    session_id=s1,
                    run_id="r1",
                    kept_id="k1",
                    file=str(proj_a / ".env"),
                    names=["KEPTKEYNEEDLE"],
                    who="Claude Code",
                    at=utc_now(),
                )
            ]
        )
        await db.add_message(
            ChatMessage(
                id="m-other",
                session_id=s3,
                role="assistant",
                content="Mentions backoff in other project",
                created_at=utc_now(),
            )
        )

    client.portal.call(seed)
    client.patch(f"/api/sessions/{s2}", json={"archived": True})

    # Branch hit with leading emoji UTF-16 offset.
    branch_hits = client.get("/api/sessions/search", params={"q": "hyg/rate-limits"}).json()["results"]
    assert len(branch_hits) == 1
    assert branch_hits[0]["match"]["in"] == "branch"
    assert branch_hits[0]["match"]["at"] == [3, 15]
    assert _utf16_slice(branch_hits[0]["match"]["text"], branch_hits[0]["match"]["at"]) == "hyg/rate-limits"

    # File hit with emoji directory UTF-16 offset.
    file_hits = client.get("/api/sessions/search", params={"q": "router.ts"}).json()["results"]
    s1_hit = next(r for r in file_hits if r["session"]["id"] == s1)
    assert s1_hit["match"]["in"] == "file"
    assert _utf16_slice(s1_hit["match"]["text"], s1_hit["match"]["at"]) == "router.ts"

    # PR number hit.
    pr_hits = client.get("/api/sessions/search", params={"q": "#214"}).json()["results"]
    assert [r["session"]["id"] for r in pr_hits] == [s1]
    assert pr_hits[0]["match"]["in"] == "pr"
    assert _utf16_slice(pr_hits[0]["match"]["text"], pr_hits[0]["match"]["at"]) == "#214"

    # Archived sessions included by default, excluded when include_archived=false.
    arch_on = client.get("/api/sessions/search", params={"q": "backoff"}).json()
    assert {r["session"]["id"] for r in arch_on["results"]} == {s2, s3}
    s2_hit = next(r for r in arch_on["results"] if r["session"]["id"] == s2)
    assert s2_hit["session"]["archived_at"] is not None
    assert _utf16_slice(s2_hit["match"]["text"], s2_hit["match"]["at"]) == "backoff"

    arch_off = client.get(
        "/api/sessions/search", params={"q": "backoff", "include_archived": "false"}
    ).json()
    assert [r["session"]["id"] for r in arch_off["results"]] == [s3]

    # Project filter and limit/has_more.
    proj_hits = client.get(
        "/api/sessions/search", params={"q": "backoff", "project": str(proj_a)}
    ).json()
    assert [r["session"]["id"] for r in proj_hits["results"]] == [s2]

    limited = client.get("/api/sessions/search", params={"q": "backoff", "limit": 1}).json()
    assert len(limited["results"]) == 1
    assert limited["has_more"] is True

    # Tool output, images, .env paths, and kept_keys are never indexed.
    for excluded in ("rawtoolneedle", "imageneedle", "KEPTKEYNEEDLE", ".env"):
        assert client.get("/api/sessions/search", params={"q": excluded}).json()["results"] == []

    # Soft-deleted sessions are hidden, restored ones return, hard-deleted ones vanish.
    client.delete(f"/api/sessions/{s3}", params={"undo": "true"})
    assert client.get(
        "/api/sessions/search", params={"q": "backoff", "include_archived": "false"}
    ).json()["results"] == []
    # Calling bare delete(only_live=True) on a soft-deleted row preserves search index rows.
    assert client.portal.call(lambda: db.delete_session(s3, only_live=True)) is False
    client.post(f"/api/sessions/{s3}/undo-delete")
    assert [
        r["session"]["id"]
        for r in client.get(
            "/api/sessions/search", params={"q": "backoff", "include_archived": "false"}
        ).json()["results"]
    ] == [s3]
    client.delete(f"/api/sessions/{s3}")
    assert client.get(
        "/api/sessions/search", params={"q": "backoff", "include_archived": "false"}
    ).json()["results"] == []


def test_first_answer_keeps_the_schema_seen_by_search(tmp_path: Path) -> None:
    model = "muse-glimmer-1.5-30b-mlx"
    path = tmp_path / "home" / "first.db"
    app = _make_app(tmp_path, path, MockLMStudioClient(loaded_models=[model]))
    with TestClient(app) as c, closing(sqlite3.connect(path)) as reader:
        headers = {"Authorization": f"Bearer {KEY}"}
        body = {"workspace_path": str(tmp_path), "model_id": model}
        sid = c.post("/api/sessions", headers=headers, json=body).json()["id"]
        before = reader.execute("PRAGMA schema_version").fetchone()
        with c.websocket_connect(f"/ws/sessions/{sid}", headers=headers) as ws:
            ws.send_json({"type": "send_message", "content": "Needle"})
            events = _receive_until(ws, lambda e: e["type"] == "status" and e.get("state") == "idle")
            assert events[-1]["last_run"]["outcome"] == "completed"
        result = c.get("/api/sessions/search", headers=headers, params={"q": "Needle"})
        assert [row["session"]["id"] for row in result.json()["results"]] == [sid]
        # FTS5 cannot reliably open its index across a concurrent schema change.
        assert reader.execute("PRAGMA schema_version").fetchone() == before


def test_bare_secret_in_first_user_message_never_indexed(tmp_path: Path) -> None:
    proj = make_repo(tmp_path / "proj")
    (proj / ".env").write_text(f"DB_PASS={SECRET}\n")
    db_path = tmp_path / "home" / "first.db"
    mock_lm = MockLMStudioClient(
        loaded_models=["muse-glimmer-1.5-30b-mlx"],
        scripted_turns=[
            [
                StreamEvent(kind="content_delta", text="Got it."),
                StreamEvent(kind="done", finish_reason="stop"),
            ]
        ],
    )
    with TestClient(_make_app(tmp_path, db_path, lmstudio=mock_lm)) as c:
        c.headers["Authorization"] = f"Bearer {KEY}"
        made = c.post(
            "/api/sessions",
            json={"workspace_path": str(proj), "model_id": "muse-glimmer-1.5-30b-mlx"},
        ).json()
        sid = made["id"]
        assert c.portal is not None

        async def send_and_wait() -> None:
            agent = c.app.state.agent  # type: ignore[attr-defined]
            await agent.handle_user_message(sid, f"Remember {SECRET} please")
            for _ in range(100):
                if not agent.is_running(sid):
                    return
                await asyncio.sleep(0.02)

        c.portal.call(send_and_wait)
        session = c.get(f"/api/sessions/{sid}").json()["session"]
        assert SECRET not in session["title"]
        assert _fts_count(db_path, SECRET) == 0
        assert c.get("/api/sessions/search", params={"q": SECRET}).json()["results"] == []


def test_bare_secret_during_upgrade_backfill_and_is_indexing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj = make_repo(tmp_path / "proj")
    (proj / ".env").write_text(f"DB_PASS={SECRET}\n")
    db_path = tmp_path / "home" / "legacy.db"
    _create_legacy_db(db_path)

    conn = sqlite3.connect(db_path)
    for idx in range(105):
        sid = f"s-{idx:03d}"
        conn.execute(
            """
            INSERT INTO sessions (id, title, workspace_path, model_id, created_at, updated_at)
            VALUES (?, ?, ?, 'm', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')
            """,
            (sid, f"Legacy {idx}" if idx else f"Secret {SECRET}", str(proj)),
        )
        conn.execute(
            """
            INSERT INTO messages (id, session_id, role, content, created_at, seq)
            VALUES (?, ?, 'user', ?, '2026-01-01T00:00:00Z', 1)
            """,
            (f"m-{idx:03d}", sid, f"Note with {SECRET}" if idx == 0 else f"Normal marker{idx:03d}"),
        )
    conn.commit()
    conn.close()

    gate = asyncio.Event()
    second_started = asyncio.Event()
    real_batch = Database.unindexed_session_batch
    calls = 0

    async def gated_batch(self: Database, **kwargs: Any) -> Any:
        nonlocal calls
        if kwargs.get("after_rowid", 0) > 0:
            calls += 1
            if calls == 1:
                second_started.set()
                await gate.wait()
        return await real_batch(self, **kwargs)

    monkeypatch.setattr(Database, "unindexed_session_batch", gated_batch)

    with TestClient(_make_app(tmp_path, db_path)) as c:
        c.headers["Authorization"] = f"Bearer {KEY}"
        assert c.portal is not None
        assert not c.app.state.agent.nets.knows("s-000")  # type: ignore[attr-defined]
        c.portal.call(asyncio.wait_for, second_started.wait(), 5.0)
        mid = c.get("/api/sessions/search", params={"q": "marker001"}).json()
        assert mid["is_indexing"] is True
        assert [r["session"]["id"] for r in mid["results"]] == ["s-001"]

        gate.set()
        c.portal.call(_wait_for_indexing, c.app)
        done = c.get("/api/sessions/search", params={"q": "marker104"}).json()
        assert done["is_indexing"] is False
        assert [r["session"]["id"] for r in done["results"]] == ["s-104"]

        assert _fts_count(db_path, SECRET) == 0
        assert c.get("/api/sessions/search", params={"q": SECRET}).json()["results"] == []


def test_bare_secret_after_restart_with_empty_nets(tmp_path: Path) -> None:
    proj = make_repo(tmp_path / "proj")
    (proj / ".env").write_text(f"DB_PASS={SECRET}\n")
    db_path = tmp_path / "home" / "restart.db"

    with TestClient(_make_app(tmp_path, db_path)) as c1:
        c1.headers["Authorization"] = f"Bearer {KEY}"
        sid = c1.post("/api/sessions", json={"workspace_path": str(proj)}).json()["id"]
        db1: Database = c1.app.state.db  # type: ignore[attr-defined]
        assert c1.portal is not None
        c1.portal.call(
            db1.add_message,
            ChatMessage(
                id="m-before",
                session_id=sid,
                role="user",
                content=f"Check {SECRET}",
                created_at=utc_now(),
            ),
        )
        assert _fts_count(db_path, SECRET) == 0

    # Simulate restart: Nets._of is completely empty.
    with TestClient(_make_app(tmp_path, db_path)) as c2:
        c2.headers["Authorization"] = f"Bearer {KEY}"
        assert not c2.app.state.agent.nets.knows(sid)  # type: ignore[attr-defined]
        assert c2.get("/api/sessions/search", params={"q": SECRET}).json()["results"] == []
        assert _fts_count(db_path, SECRET) == 0

        db2: Database = c2.app.state.db  # type: ignore[attr-defined]
        assert c2.portal is not None
        c2.portal.call(
            db2.add_message,
            ChatMessage(
                id="m-after",
                session_id=sid,
                role="user",
                content=f"Again {SECRET}",
                created_at=utc_now(),
            ),
        )
        assert not c2.app.state.agent.nets.knows(sid)  # type: ignore[attr-defined]
        assert _fts_count(db_path, SECRET) == 0
        assert c2.get("/api/sessions/search", params={"q": SECRET}).json()["results"] == []


def test_bare_secret_in_newly_added_subdir_env_and_keys_on_change(
    client: TestClient, tmp_path: Path
) -> None:
    proj = make_repo(tmp_path / "proj")
    sub = proj / "sub"
    sub.mkdir()
    sid = client.post("/api/sessions", json={"workspace_path": str(proj)}).json()["id"]
    db: Database = client.app.state.db  # type: ignore[attr-defined]
    db_path = db.db_path
    assert client.portal is not None

    # Prime cache before sub/.env exists, and index an existing message mentioning the future secret.
    assert client.get("/api/sessions/search", params={"q": "nothing"}).status_code == 200
    client.portal.call(
        db.add_message,
        ChatMessage(
            id="m-pre",
            session_id=sid,
            role="user",
            content=f"Early note {SECRET}",
            created_at=utc_now(),
        ),
    )

    # Add a brand new .env in the existing subdirectory without calling keys.on_change.
    (sub / ".env").write_text(f"DB_PASS={SECRET}\n")

    assert client.get("/api/sessions/search", params={"q": SECRET}).json()["results"] == []
    assert _fts_count(db_path, SECRET) == 0

    client.portal.call(
        db.add_message,
        ChatMessage(
            id="m-post",
            session_id=sid,
            role="user",
            content=f"Later note {SECRET}",
            created_at=utc_now(),
        ),
    )
    assert client.get("/api/sessions/search", params={"q": SECRET}).json()["results"] == []
    assert _fts_count(db_path, SECRET) == 0

    # keys.on_change also triggers cache refresh and project reindexing.
    second = "an0th3rKey7"
    client.portal.call(
        db.add_message,
        ChatMessage(
            id="m-pre-2",
            session_id=sid,
            role="user",
            content=f"Second {second}",
            created_at=utc_now(),
        ),
    )
    before = env.read(f"DB_PASS={SECRET}\n")
    (sub / ".env").write_text(f"DB_PASS={SECRET}\nAPI_KEY={second}\n")
    now = env.read(f"DB_PASS={SECRET}\nAPI_KEY={second}\n")
    keys = client.app.state.keys  # type: ignore[attr-defined]
    assert keys.on_change is not None
    client.portal.call(keys.on_change, str(sub / ".env"), before, now)
    # Check FTS index immediately before querying so search cannot mask a broken on_keys_change.
    assert _fts_count(db_path, second) == 0
    assert client.get("/api/sessions/search", params={"q": second}).json()["results"] == []


def test_5000_session_benchmark_under_30ms(tmp_path: Path) -> None:
    proj = tmp_path / "bench"
    proj.mkdir()
    db_path = tmp_path / "home" / "bench.db"
    _create_legacy_db(db_path)

    conn = sqlite3.connect(db_path)
    conn.execute("BEGIN")
    sessions_rows = [
        (
            f"s-{i:04d}",
            f"Rate limits task {i}" if i == 4200 else f"Session work item {i}",
            str(proj),
            "m",
            "2026-01-01T00:00:00Z",
            "2026-01-01T00:00:00Z",
        )
        for i in range(5000)
    ]
    conn.executemany(
        """
        INSERT INTO sessions (id, title, workspace_path, model_id, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        sessions_rows,
    )
    msg_rows = []
    for i in range(5000):
        for seq in range(1, 41):
            if i == 1234 and seq == 20:
                text = "Clamped backoff in router.ts to 30 seconds"
            elif i % 100 == 0 and seq == 10:
                text = f"Adjusted router retry policy for batch {i}"
            else:
                text = f"Routine update number {seq} for conversation {i} in workspace"
            msg_rows.append(
                (
                    f"m-{i:04d}-{seq:02d}",
                    f"s-{i:04d}",
                    "user" if seq % 2 else "assistant",
                    text,
                    "2026-01-01T00:00:00Z",
                    seq,
                )
            )
    conn.executemany(
        """
        INSERT INTO messages (id, session_id, role, content, created_at, seq)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        msg_rows,
    )
    conn.execute("COMMIT")
    conn.close()

    with TestClient(_make_app(tmp_path, db_path)) as c:
        c.headers["Authorization"] = f"Bearer {KEY}"
        assert c.portal is not None
        c.portal.call(_wait_for_indexing, c.app, 60.0)

        for query, expected_id in (("backoff", "s-1234"), ("router", "s-0000")):
            samples = []
            for _ in range(5):
                started = time.perf_counter()
                resp = c.get("/api/sessions/search", params={"q": query})
                samples.append((time.perf_counter() - started) * 1000.0)
                assert resp.status_code == 200
                assert expected_id in [r["session"]["id"] for r in resp.json()["results"]]
            elapsed_ms = min(samples)
            # Beside other work Windows needs about 70 ms. To look through all 200,000 messages would add 130 ms to that.
            assert elapsed_ms < (150.0 if sys.platform == "win32" else 30.0), f"{query} took {elapsed_ms:.2f} ms"


def test_upgrade_backfill_indexes_messages_even_after_metadata_update(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    db_path = tmp_path / "home" / "mid.db"
    _create_legacy_db(db_path)

    conn = sqlite3.connect(db_path)
    for idx in range(105):
        sid = f"s-{idx:03d}"
        conn.execute(
            """
            INSERT INTO sessions (id, title, workspace_path, model_id, created_at, updated_at)
            VALUES (?, ?, ?, 'm', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')
            """,
            (sid, f"Legacy {idx}", str(proj)),
        )
        conn.execute(
            """
            INSERT INTO messages (id, session_id, role, content, created_at, seq)
            VALUES (?, ?, 'user', ?, '2026-01-01T00:00:00Z', 1)
            """,
            (f"m-{idx:03d}", sid, f"Old content marker{idx:03d}"),
        )
    conn.commit()
    conn.close()

    gate = asyncio.Event()
    second_started = asyncio.Event()
    real_batch = Database.unindexed_session_batch
    calls = 0

    async def gated_batch(self: Database, **kwargs: Any) -> Any:
        nonlocal calls
        if kwargs.get("after_rowid", 0) > 0:
            calls += 1
            if calls == 1:
                second_started.set()
                await gate.wait()
        return await real_batch(self, **kwargs)

    monkeypatch.setattr(Database, "unindexed_session_batch", gated_batch)

    with TestClient(_make_app(tmp_path, db_path)) as c:
        c.headers["Authorization"] = f"Bearer {KEY}"
        db: Database = c.app.state.db  # type: ignore[attr-defined]
        assert c.portal is not None
        c.portal.call(asyncio.wait_for, second_started.wait(), 5.0)
        # Mutate metadata of s-104 before backfill reaches batch 2.
        c.portal.call(lambda: db.update_session("s-104", title="Renamed 104"))
        c.portal.call(
            db.save_work,
            "s-104",
            WorkRecord(folder=str(proj), project=str(proj), facts=Facts(branch="hyg/s-104")).model_dump_json(
                exclude_defaults=True
            ),
        )
        gate.set()
        c.portal.call(_wait_for_indexing, c.app)

        hits = c.get("/api/sessions/search", params={"q": "marker104"}).json()["results"]
        assert [r["session"]["id"] for r in hits] == ["s-104"]
        assert hits[0]["match"]["message_id"] == "m-104"


def test_search_scrubs_all_session_summary_fields_after_restart(tmp_path: Path) -> None:
    proj = make_repo(tmp_path / "proj")
    (proj / ".env").write_text(f"DB_PASS={SECRET}\n")
    db_path = tmp_path / "home" / "fields.db"
    start_sha = "0123456789abcdef0123456789abcdef01234567"
    tip_sha = "fedcba9876543210fedcba9876543210fedcba98"

    with TestClient(_make_app(tmp_path, db_path)) as c1:
        c1.headers["Authorization"] = f"Bearer {KEY}"
        sid = c1.post("/api/sessions", json={"workspace_path": str(proj)}).json()["id"]
        other = c1.post("/api/sessions", json={"workspace_path": str(proj)}).json()["id"]
        db1: Database = c1.app.state.db  # type: ignore[attr-defined]
        assert c1.portal is not None

        async def seed() -> None:
            await db1.add_message(
                ChatMessage(
                    id="m-hit",
                    session_id=sid,
                    role="assistant",
                    content="Matched summaryneedleword here",
                    created_at=utc_now(),
                )
            )
            await db1.update_focus(sid, f"Focus {SECRET}")
            await db1.update_plan(sid, [PlanStep(title=f"Plan {SECRET}", status="in_progress")])
            await db1.begin_run(sid, utc_now())
            await db1.end_run(sid, "error", f"Failed {SECRET}.")

        c1.portal.call(seed)

    with TestClient(_make_app(tmp_path, db_path)) as c2:
        c2.headers["Authorization"] = f"Bearer {KEY}"
        assert not c2.app.state.agent.nets.knows(sid)  # type: ignore[attr-defined]
        work = c2.app.state.work  # type: ignore[attr-defined]
        projects = c2.app.state.projects  # type: ignore[attr-defined]
        assert c2.portal is not None
        c2.portal.call(
            lambda: projects.change(
                str(proj), checks=[ChosenCheck(id="c1", name="pytest", command="pytest")]
            )
        )
        record = WorkRecord(
            folder=str(proj),
            project=str(proj),
            start=start_sha,
            touched=["a.txt"],
            facts=Facts(
                branch=f"hyg/{SECRET}",
                target="main",
                tip=tip_sha,
                tree=tip_sha,
                files=1,
                paths=["a.txt"],
                results=[
                    CheckResult(
                        check="c1",
                        name="pytest",
                        state="failed",
                        first_failure=f"Assertion {SECRET}",
                        tree=tip_sha,
                    )
                ],
            ),
            others=[OtherWork(id=other, files=[f"{SECRET}.py"], kind="lines")],
        )
        work._records[sid] = record
        work.live(other).title = f"Sibling {SECRET}"
        work._records[other] = WorkRecord(folder=str(proj), project=str(proj))

        hits = c2.get("/api/sessions/search", params={"q": "summaryneedleword"}).json()["results"]
        assert len(hits) == 1
        session_json = hits[0]["session"]
        assert session_json["id"] == sid
        assert SECRET not in json.dumps(session_json)
        assert session_json["work"]["main"]["piece"] == f"range:{start_sha}..{tip_sha}"


def test_learn_keys_failure_retries_and_scrubs_title_and_branch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj = make_repo(tmp_path / "proj")
    (proj / ".env").write_text(f"DB_PASS={SECRET}\n")
    db_path = tmp_path / "home" / "retry.db"
    mock_lm = MockLMStudioClient(
        loaded_models=["muse-glimmer-1.5-30b-mlx"],
        scripted_turns=[
            [
                StreamEvent(kind="content_delta", text="Done."),
                StreamEvent(kind="done", finish_reason="stop"),
            ]
        ],
    )
    with TestClient(_make_app(tmp_path, db_path, lmstudio=mock_lm)) as c:
        c.headers["Authorization"] = f"Bearer {KEY}"
        made = c.post(
            "/api/sessions",
            json={
                "workspace_path": str(proj),
                "own_copy": True,
                "model_id": "muse-glimmer-1.5-30b-mlx",
            },
        ).json()
        sid = made["id"]
        copy_path = made["workspace_path"]
        agent = c.app.state.agent  # type: ignore[attr-defined]
        real_begin = agent.nets.begin
        attempts = 0

        async def flaky_begin(session_id: str, *folders: str, **kwargs: Any) -> None:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise TimeoutError("timed out")
            await real_begin(session_id, *folders, **kwargs)

        monkeypatch.setattr(agent.nets, "begin", flaky_begin)
        assert c.portal is not None

        async def send_and_wait() -> None:
            await agent.handle_user_message(sid, f"Remember {SECRET} please")
            for _ in range(100):
                if not agent.is_running(sid):
                    return
                await asyncio.sleep(0.02)

        c.portal.call(send_and_wait)
        branch = c.portal.call(git_work.current_branch, copy_path) or ""
        session = c.get(f"/api/sessions/{sid}").json()["session"]
        assert attempts >= 2
        assert agent.nets.knows(sid)
        assert SECRET not in session["title"]
        assert SECRET not in branch
        assert _fts_count(db_path, SECRET) == 0
        assert c.get("/api/sessions/search", params={"q": SECRET}).json()["results"] == []


def test_large_repo_over_512_dirs_catches_new_subdir_env_immediately(
    client: TestClient, tmp_path: Path
) -> None:
    proj = make_repo(tmp_path / "many")
    for idx in range(550):
        (proj / f"pkg{idx:03d}").mkdir()
    sid = client.post("/api/sessions", json={"workspace_path": str(proj)}).json()["id"]
    db: Database = client.app.state.db  # type: ignore[attr-defined]
    assert client.portal is not None

    assert client.get("/api/sessions/search", params={"q": "nothing"}).status_code == 200
    (proj / "pkg540" / ".env").write_text(f"DB_PASS={SECRET}\n")
    client.portal.call(
        db.add_message,
        ChatMessage(
            id="m-540",
            session_id=sid,
            role="user",
            content=f"Immediate {SECRET}",
            created_at=utc_now(),
        ),
    )
    assert _fts_count(db.db_path, SECRET) == 0
    assert client.get("/api/sessions/search", params={"q": SECRET}).json()["results"] == []


def test_soft_delete_reindex_and_undo_delete_rescrubs(
    client: TestClient, tmp_path: Path
) -> None:
    proj = make_repo(tmp_path / "proj")
    sid = client.post("/api/sessions", json={"workspace_path": str(proj)}).json()["id"]
    db: Database = client.app.state.db  # type: ignore[attr-defined]
    agent = client.app.state.agent  # type: ignore[attr-defined]
    search = client.app.state.search  # type: ignore[attr-defined]
    new_secret = "n3wUndoPass8"
    assert client.portal is not None

    async def seed() -> None:
        await agent.nets.begin(sid, str(proj))
        await db.add_message(
            ChatMessage(
                id="m-keep",
                session_id=sid,
                role="user",
                content="restorablereally",
                created_at=utc_now(),
            )
        )
        await db.add_message(
            ChatMessage(
                id="m-sec",
                session_id=sid,
                role="user",
                content=f"Will become secret {new_secret}",
                created_at=utc_now(),
            )
        )

    client.portal.call(seed)
    assert client.delete(f"/api/sessions/{sid}", params={"undo": "true"}).status_code == 200
    # Inline reindex while soft-deleted must leave existing FTS rows alone.
    client.portal.call(db.reindex_session_inline, sid, search.scrub)
    assert _fts_count(db.db_path, "restorablereally") == 1

    # Add a new secret during the undo grace window.
    (proj / ".env").write_text(f"DB_PASS={new_secret}\n")
    assert client.post(f"/api/sessions/{sid}/undo-delete").status_code == 200
    assert [
        r["session"]["id"]
        for r in client.get("/api/sessions/search", params={"q": "restorablereally"}).json()["results"]
    ] == [sid]
    assert _fts_count(db.db_path, new_secret) == 0
    assert client.get("/api/sessions/search", params={"q": new_secret}).json()["results"] == []


def test_rejected_top_hit_falls_back_and_project_filter_uses_single_cursor(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj_a = make_repo(tmp_path / "proj-a")
    (proj_a / "sub").mkdir()
    proj_z = make_repo(tmp_path / "proj-z")
    db: Database = client.app.state.db  # type: ignore[attr-defined]
    assert client.portal is not None

    s1 = client.post("/api/sessions", json={"workspace_path": str(proj_a)}).json()["id"]
    token_secret = "alphaS3cr3t9"

    async def seed_fallback() -> None:
        await db.add_message(
            ChatMessage(
                id="m-top",
                session_id=s1,
                role="user",
                content=token_secret,
                created_at=utc_now(),
            )
        )
        await db.add_message(
            ChatMessage(
                id="m-low",
                session_id=s1,
                role="assistant",
                content="alpha ordinary fallback context words here",
                created_at=utc_now(),
            )
        )

    client.portal.call(seed_fallback)
    assert client.get("/api/sessions/search", params={"q": "nothing"}).status_code == 200
    (proj_a / "sub" / ".env").write_text(f"DB_PASS={token_secret}\n")

    # Background reindexing leaves m-top stale in FTS5 temporarily, yet m-low must still match.
    monkeypatch.setattr(search_mod, "_INLINE_REINDEX_CAP", 0)
    res = client.get("/api/sessions/search", params={"q": "alpha"}).json()["results"]
    assert len(res) == 1
    assert res[0]["session"]["id"] == s1
    assert res[0]["match"]["message_id"] == "m-low"
    assert client.get("/api/sessions/search", params={"q": token_secret}).json()["results"] == []
    search = client.app.state.search  # type: ignore[attr-defined]
    if search._reindex_tasks:
        client.portal.call(lambda: asyncio.gather(*list(search._reindex_tasks)))

    # Project filter across > 128 matching sessions uses a single FTS5 cursor scan.
    async def seed_projects() -> str:
        for idx in range(150):
            made = await db.create_session(
                session_id=f"pa-{idx:03d}",
                title=f"Proj A {idx}",
                workspace_path=str(proj_a),
                model_id="m",
            )
            await db.add_message(
                ChatMessage(
                    id=f"mpa-{idx:03d}",
                    session_id=made.id,
                    role="assistant",
                    content="sharedprojneedle",
                    created_at=utc_now(),
                )
            )
        last = await db.create_session(
            session_id="pz-last",
            title="Proj Z",
            workspace_path=str(proj_z),
            model_id="m",
        )
        await db.add_message(
            ChatMessage(
                id="mpz-last",
                session_id=last.id,
                role="assistant",
                content="sharedprojneedle extra words lowering bm25 score here",
                created_at=utc_now(),
            )
        )
        return last.id

    pz_id = client.portal.call(seed_projects)
    real_iter = db.iter_search_candidates
    iter_calls = 0

    def counted_iter(*args: Any, **kwargs: Any) -> Any:
        nonlocal iter_calls
        iter_calls += 1
        return real_iter(*args, **kwargs)

    monkeypatch.setattr(db, "iter_search_candidates", counted_iter)
    proj_hits = client.get(
        "/api/sessions/search", params={"q": "sharedprojneedle", "project": str(proj_z)}
    ).json()["results"]
    assert [r["session"]["id"] for r in proj_hits] == [pz_id]
    assert iter_calls == 1


def test_on_keys_change_force_rereads_same_mark_and_backgrounds_large_reindex(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj = make_repo(tmp_path / "proj")
    env_file = proj / ".env"
    val_a = "a1a1a1Key9"
    val_b = "b2b2b2Key9"
    val_c = "c3c3c3Key9"
    env_file.write_text(f"DB_PASS={val_a}\n")
    db: Database = client.app.state.db  # type: ignore[attr-defined]
    search = client.app.state.search  # type: ignore[attr-defined]
    keys = client.app.state.keys  # type: ignore[attr-defined]
    sid = client.post("/api/sessions", json={"workspace_path": str(proj)}).json()["id"]
    assert client.portal is not None

    # Prime cache with val_a and add an indexed message holding val_b before overwriting .env.
    assert client.get("/api/sessions/search", params={"q": "nothing"}).status_code == 200
    client.portal.call(
        db.add_message,
        ChatMessage(
            id="m-same-mark",
            session_id=sid,
            role="user",
            content=f"Value {val_b}",
            created_at=utc_now(),
        ),
    )
    orig_stat = os.stat(env_file)
    with open(env_file, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(f"DB_PASS={val_b}\n")
    os.utime(env_file, ns=(orig_stat.st_atime_ns, orig_stat.st_mtime_ns))
    after_stat = os.stat(env_file)
    assert (after_stat.st_mtime_ns, after_stat.st_size, after_stat.st_ino) == (
        orig_stat.st_mtime_ns,
        orig_stat.st_size,
        orig_stat.st_ino,
    )
    client.portal.call(keys.on_change, str(env_file), env.read(f"DB_PASS={val_a}\n"), env.read(f"DB_PASS={val_b}\n"))
    assert _fts_count(db.db_path, val_b) == 0

    # Large projects schedule reindexing as a tracked background task instead of holding the file lock.
    monkeypatch.setattr(search_mod, "_INLINE_REINDEX_CAP", 0)
    client.portal.call(
        db.add_message,
        ChatMessage(
            id="m-bg",
            session_id=sid,
            role="user",
            content=f"Bg {val_c}",
            created_at=utc_now(),
        ),
    )
    env_file.write_text(f"DB_PASS={val_c}\n")

    async def trigger_bg() -> int:
        release = asyncio.Event()
        batches = search._reindex_sessions_in_batches

        async def blocked(sessions: list[tuple[str, tuple[str, ...]]]) -> None:
            await release.wait()
            await batches(sessions)

        monkeypatch.setattr(search, "_reindex_sessions_in_batches", blocked)
        try:
            async with asyncio.timeout(5):
                await keys.on_change(str(env_file), env.read(f"DB_PASS={val_b}\n"), env.read(f"DB_PASS={val_c}\n"))
            pending = len(search._reindex_tasks)
        finally:
            release.set()
            await asyncio.gather(*list(search._reindex_tasks))
        return pending

    assert client.portal.call(trigger_bg) >= 1
    assert _fts_count(db.db_path, val_c) == 0


async def test_incomplete_dir_walk_ttl_and_to_thread_stale_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    proj = make_repo(tmp_path / "huge")
    for idx in range(5):
        (proj / f"d{idx}").mkdir()
    db = Database(tmp_path / "s.db")
    await db.init()
    idx = search_mod.SearchIndex(db)

    # Cap dir marks below directory count so dirs_complete becomes False.
    monkeypatch.setattr(search_mod, "_MOST_DIR_MARKS", 2)
    monkeypatch.setattr(search_mod, "_INCOMPLETE_TTL_SECONDS", 10.0)
    key_calls = 0
    orig_files = search_mod.files_with_keys

    async def spy_files(root: str) -> Any:
        nonlocal key_calls
        key_calls += 1
        return await orig_files(root)

    stale_threads: list[int] = []
    orig_stale = search_mod._is_stale

    def spy_stale(entry: Any, now: float | None = None) -> bool:
        stale_threads.append(threading.get_ident())
        return orig_stale(entry, now)

    monkeypatch.setattr(search_mod, "files_with_keys", spy_files)
    monkeypatch.setattr(search_mod, "_is_stale", spy_stale)

    root, _ = await idx.refresh_folder(str(proj))
    assert root is not None
    assert key_calls == 1
    entry = idx._projects[root]
    assert entry.dirs_complete is False

    # Within the 10 s TTL, incomplete dir walk is not treated as stale and runs off the main thread.
    await idx.refresh_folder(str(proj))
    assert key_calls == 1
    assert stale_threads and stale_threads[-1] != threading.get_ident()

    # Once the TTL elapses, refresh_folder rescans.
    entry.refreshed_at -= 11.0
    await idx.refresh_folder(str(proj))
    assert key_calls == 2


async def test_update_message_index_search_false_skips_prepare_and_fts(tmp_path: Path) -> None:
    db = Database(tmp_path / "stream.db")
    await db.init()
    prepare_calls: list[str] = []

    async def spy_prepare(sid: str, *args: Any, **kwargs: Any) -> None:
        prepare_calls.append(sid)

    db.prepare_search = spy_prepare
    session = await db.create_session(title="Stream", workspace_path=str(tmp_path), model_id="default")
    prepare_calls.clear()

    msg = ChatMessage(
        id="m-stream",
        session_id=session.id,
        role="assistant",
        content="",
        created_at=utc_now(),
    )
    await db.add_message(msg)
    prepare_calls.clear()

    msg.content = "streamingneedlealpha"
    await db.update_message(msg, index_search=False)
    assert prepare_calls == []
    assert _fts_count(db.db_path, "streamingneedlealpha") == 0

    msg.content = "streamingneedlefinal"
    await db.update_message(msg, index_search=True)
    assert prepare_calls == [session.id]
    assert _fts_count(db.db_path, "streamingneedlefinal") == 1
