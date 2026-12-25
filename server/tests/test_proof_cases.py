"""Histories that the proof once got wrong. Each script in `histories` makes the project in `repo` and the copy
of an agent in `copy`, and its header says what became of the work, with the number of lines that are missing."""

from __future__ import annotations

import asyncio
import os
import re
import subprocess
from pathlib import Path

from office import git, needs_engine, own_surroundings  # noqa: F401

from hypergravity_server.engine import Engine

pytestmark = needs_engine

_EXPECTED = re.compile(r"^# expects: (\w+)(?: (\d+))?(?:, (\d+) changed)?$", re.M)


async def _tell(script: Path, place: Path, engine: Engine) -> str | None:
    """What is wrong, if anything."""
    expected = _EXPECTED.search(script.read_text())
    assert expected, f"{script.name} does not say what it expects"
    place.mkdir()
    made = await asyncio.to_thread(
        subprocess.run, ["/bin/bash", str(script), str(place)], cwd=place, capture_output=True, text=True, timeout=120
    )
    assert made.returncode == 0, f"{script.name}: {made.stderr}"
    # The helper remembers where a copy started. Its own history knows it, too.
    start = git(place / "copy", "log", "-g", "--format=%H").splitlines()[-1]
    facts = await engine.ask("facts", limit=120, path=str(place / "copy"), target="main", **{"from": start})
    landed = facts["landed"]
    state, missing, changed = landed["state"], landed.get("missing"), landed.get("changed")
    if state != expected[1] or expected[2] and missing != int(expected[2]) or expected[3] and changed != int(expected[3]):
        return f"{script.stem}: should be {expected[0].removeprefix('# expects: ')}, is {state}, {missing} missing, {changed} changed"
    return None


async def test_every_history(tmp_path: Path) -> None:
    folder, chosen = Path(__file__).parent / "histories", os.environ.get("HYPERGRAVITY_CASE")
    scripts = sorted(script for script in folder.glob("*.sh") if chosen in (None, script.stem))
    assert scripts
    engine, turns = Engine(), asyncio.Semaphore(6)

    async def one(script: Path) -> str | None:
        async with turns:
            return await _tell(script, tmp_path.resolve() / script.stem, engine)

    try:
        wrong = [line for line in await asyncio.gather(*map(one, scripts)) if line]
    finally:
        await engine.close()
    assert not wrong, "\n".join(wrong)
