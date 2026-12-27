"""Measure a synthetic year in a temporary helper database. Run with PYTHONPATH=server."""

import asyncio
import json
import os
import random
import sqlite3
import statistics
import tempfile
import time
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

from hypergravity_server import packing
from hypergravity_server.db import Database, _index_sessions_sync
from hypergravity_server.search import SearchIndex


def populate(path: Path) -> None:
    rng = random.Random(42)
    ids = []
    with closing(sqlite3.connect(path)) as conn, conn:
        for n in range(2000):
            sid = f"s{n}"
            ids.append(sid)
            date = (datetime.now(UTC) - timedelta(days=365 - n * 365 // 2000)).strftime("%Y-%m-%dT%H:%M:%SZ")
            conn.execute(
                """INSERT INTO sessions(id,title,workspace_path,model_id,created_at,updated_at,archived_at)
                   VALUES(?,?,?,?,?,?,?)""",
                (sid, f"Check the build {n}", str(path.parent / "example"), "local", date, date, date if n < 1800 else None),
            )
            for i in range(20):
                mid = f"{sid}-{i}"
                body = f"Please check the changes in file {n} before moving on to part {i}."
                calls = []
                if i % 2:
                    output = "".join(
                        f"tests/project_{x%37}/test_example_{x%719}.py::test_build_{x%511} PASSED in {x/1e6:.6f}s\n"
                        for x in rng.choices(range(1000000), k=140)
                    )
                    calls.append(dict(id=mid, name="run", arguments_json="{}", status="completed", output=output))
                    body = f"All checks passed for part {i}. The next change is ready for review."
                if i == 0 and n % 100 == 0:
                    body += " yearneedle"
                conn.execute(
                    """INSERT INTO messages(id,session_id,role,content,tool_calls_json,created_at,seq)
                       VALUES(?,?,?,?,?,?,?)""",
                    (mid, sid, "assistant" if calls else "user", body, json.dumps(calls), date, i + 1),
                )
    for start in range(0, len(ids), 100):
        _index_sessions_sync(path, ids[start:start + 100], lambda _, text: text, only_unindexed=False)


async def measure(db: Database) -> None:
    search = SearchIndex(db)
    samples = {name: [] for name in ("init", "open", "search", "list")}
    for _ in range(9):
        start = time.perf_counter()
        await db.init()
        opened = time.perf_counter()
        assert len(await db.list_messages("s500")) == 20
        searched = time.perf_counter()
        assert len((await search.query("yearneedle"))["results"]) == 20
        listed = time.perf_counter()
        assert len(await db.list_sessions(include_archived=False)) == 200
        for times, interval in zip(samples.values(), (
            opened - start, searched - opened, listed - searched, time.perf_counter() - listed,
        ), strict=True):
            times.append(interval * 1000)
    with closing(sqlite3.connect(db.db_path)) as conn:
        free = conn.execute("PRAGMA freelist_count").fetchone()[0]
        size = conn.execute("PRAGMA page_size").fetchone()[0]
    print("bytes", db.db_path.stat().st_size, "reusable", size * free)
    print("median ms", {k: round(statistics.median(v), 2) for k, v in samples.items()})


async def helper(folder: Path, db: Database) -> None:
    import httpx

    from hypergravity_server.config import ServerConfig
    from hypergravity_server.lmstudio import LMStudioClient
    from hypergravity_server.main import create_app

    url = "http://127.0.0.1:9"
    token = "temporary-test-token"
    start = time.perf_counter()
    config = ServerConfig(token=token, default_workspace=str(folder / "example"), lm_studio_url=url)
    app = create_app(config=config, db=db, lmstudio=LMStudioClient(base_url=url),
                     enable_mdns=False, enable_wormhole=False)
    async with app.router.lifespan_context(app):
        print("helper startup ms", round((time.perf_counter() - start) * 1000, 2))
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 50000))
        headers = {"Authorization": f"Bearer {token}"}
        async with httpx.AsyncClient(transport=transport, base_url="http://mac", headers=headers) as client:
            for path, field, count in (
                ("/api/sessions/s500", "messages", 20),
                ("/api/sessions/search?q=yearneedle", "results", 20),
                ("/api/sessions", "sessions", 200),
            ):
                times = []
                for _ in range(9):
                    start = time.perf_counter()
                    response = await client.get(path)
                    times.append((time.perf_counter() - start) * 1000)
                    response.raise_for_status()
                    assert len(response.json()[field]) == count
                print(field, "median ms", round(statistics.median(times), 2))


async def main() -> None:
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        os.environ.update(HOME=folder, HYPERGRAVITY_CONFIG=str(root / "config.json"),
                          HYPERGRAVITY_AGENTS_IN=folder, HYPERGRAVITY_DB=str(root / "year.db"))
        (root / "example").mkdir()
        db = Database(root / "year.db")
        await db.init()
        populate(db.db_path)
        await measure(db)
        await helper(root, Database(db.db_path))
        start = time.perf_counter()
        cursor = 0
        peak = 0
        with closing(sqlite3.connect(db.db_path)) as live:
            live.execute("SELECT count(*) FROM sessions").fetchone()
            while (cursor := packing.batch(db.db_path, cursor)) is not None:
                peak = max(peak, Path(f"{db.db_path}-wal").stat().st_size)
        print("largest WAL sampled between batches", peak)
        print("packing seconds", round(time.perf_counter() - start, 2))
        await measure(db)
        await helper(root, Database(db.db_path))


if __name__ == "__main__":
    asyncio.run(main())
