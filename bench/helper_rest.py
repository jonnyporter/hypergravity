"""Run with PYTHONPATH=server and the helper Python. No listener, client or real workspace."""

from __future__ import annotations

import asyncio
import os
import resource
import sys
import time
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import patch


def cpu() -> tuple[float, float]:
    children = resource.getrusage(resource.RUSAGE_CHILDREN)
    return time.process_time(), children.ru_utime + children.ru_stime


async def measure(folder: Path, seconds: int) -> None:
    from hypergravity_server.config import ServerConfig
    from hypergravity_server.db import Database
    from hypergravity_server.lmstudio import LMStudioClient
    from hypergravity_server.main import create_app

    url = "http://127.0.0.1:9"
    db = Database(folder / "test.db")
    app = create_app(
        config=ServerConfig(token="test-token-only", default_workspace=str(folder), lm_studio_url=url),
        db=db, lmstudio=LMStudioClient(base_url=url), enable_mdns=False, enable_wormhole=False,
    )
    loop = asyncio.get_running_loop()
    counts: Counter[str] = Counter()
    schedule = loop.call_at

    def call_at(when: float, *args: Any, **kwargs: Any) -> asyncio.TimerHandle:
        frame = sys._getframe(1)
        while frame and "hypergravity_server" not in frame.f_code.co_filename:
            frame = frame.f_back
        if frame:
            code = frame.f_code
            counts[f"{Path(code.co_filename).name} {code.co_name} {when - loop.time():.1f}s"] += 1
        return schedule(when, *args, **kwargs)

    async with app.router.lifespan_context(app):
        await asyncio.sleep(5)
        with patch.object(loop, "call_at", call_at), patch.object(db, "_connect", wraps=db._connect) as connect:
            start = time.monotonic()
            parent, children = cpu()
            await asyncio.sleep(seconds)
            elapsed = time.monotonic() - start
            end, exited = cpu()
            print(f"{elapsed:.2f}s, helper {(end-parent)*100/elapsed:.4f}%, children {(exited-children)*100/elapsed:.4f}%")
            print(f"Database connections: {connect.call_count}")
            for name, count in counts.most_common():
                print(count, name)


if __name__ == "__main__":
    with TemporaryDirectory() as home:
        os.environ.update(HOME=home, HYPERGRAVITY_AGENTS_IN=home, HYPERGRAVITY_CONFIG=f"{home}/config.json")
        asyncio.run(measure(Path(home), int(os.environ.get("IDLE_SECONDS", 600))))
