"""Optional local test. Run pytest -s tests/measure_reflex.py with test Hands and no account."""

from __future__ import annotations

import statistics
import time
from typing import Any

from support.fake_hands import MAIL, TEST_APP, Stage
from support.scripted_model import ScriptedModel
from test_computer_session import begin, stage  # noqa: F401


def report(name: str, times: list[float]) -> None:
    print(name, len(times), "median ms", round(statistics.median(times) * 1000, 2),
          "p95 ms", round(sorted(times)[int(0.95 * len(times)) - 1] * 1000, 2))


async def test_local_latency(begin: Any, stage: Stage) -> None:
    session = await begin(ScriptedModel("Unexpected model request."))
    session.computer.take_over(session.id, "", live=True)
    db = session.runner.db
    for label, command, expected in (
        ("Single", "scroll down", ["down"]),
        ("Combined", "Switch to Mail and scroll down", ["down"]),
        ("Correction", "Scroll down 2 pages, no, up a little", ["up"]),
        ("Pair", "Scroll to the top then down half a page", ["top", "down"]),
    ):
        durations = []
        start = len(stage.asked("scroll"))
        for i in range(21):
            stage.play("apps", front=TEST_APP)
            if label == "Combined":
                stage.play("apps", front=MAIL)
            t = time.perf_counter()
            await session.says(command)
            assert await session.done() == "completed"
            assert not session.model.requests
            if i:
                durations.append(time.perf_counter() - t)
        assert [move["to"] for move in stage.asked("scroll")[start:]] == expected * 21
        report(label, durations)
    assert len(stage.asked("scroll")) == 105 and len(stage.asked("open")) == 21
    async with db._connect() as conn:
        await conn.executemany(
            "INSERT INTO messages(id, session_id, role, content, created_at, seq) VALUES (?, ?, 'user', ?, ?, ?)",
            [(f"fixture{i}", session.id, "scroll up", "2026-01-01T00:00:00Z", i + 1000) for i in range(1000)],
        )
        await conn.commit()
    timings: dict[str, list[float]] = {"Full history": [], "Latest request": []}
    for _ in range(20):
        t = time.perf_counter()
        assert (await db.list_messages(session.id))[-1].content == "scroll up"
        timings["Full history"].append(time.perf_counter() - t)
        t = time.perf_counter()
        assert await db.last_plain_request(session.id) == "scroll up"
        timings["Latest request"].append(time.perf_counter() - t)
    for name, times in timings.items():
        report(name, times)
