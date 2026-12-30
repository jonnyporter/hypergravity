"""Histories that the proof once got wrong. Each script in `histories` makes the project in `repo` and the copy
of an agent in `copy`, and its header says what became of the work, with the number of lines that are missing,
and where it matters also how many were changed later and how many it wrote."""

from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys
from pathlib import Path

from office import git, needs_engine, own_surroundings  # noqa: F401

from hypergravity_server.engine import Engine

pytestmark = needs_engine
# The scripts are written for the tools of the Mac. A folder on Windows does not show Git what is a program or a link either, so there
# it is told.
_ELSEWHERE = '''
sed() { if [ "$1" = -i ] && [ -z "$2" ]; then shift 2; command sed -i "$@"; else command sed "$@"; fi; }
'''
_ON_WINDOWS = '''
chmod() { command chmod "$@"; git -C "$(dirname "$2")" update-index --add --chmod="$1" "$(basename "$2")"; }
ln() { printf %s "$2" > "$3"; git update-index --add --cacheinfo "120000,$(git hash-object -w "$3"),$3"; }
'''
BASH = r"C:\Program Files\Git\bin\bash.exe" if sys.platform == "win32" else "/bin/bash"

_EXPECTED = re.compile(r"^# expects: (\w+)(?: (\d+))?(?:, (\d+) changed)?(?:, (\d+) lines)?$", re.M)


async def make_history(script: Path, place: Path) -> None:
    place.mkdir()
    env = dict(os.environ)
    if sys.platform != "darwin":
        first = place.with_name(f"{place.name}.first")
        first.write_text(_ELSEWHERE + (_ON_WINDOWS if sys.platform == "win32" else ""), encoding="utf-8", newline="\n")
        env["BASH_ENV"] = first.as_posix()
    made = await asyncio.to_thread(
        subprocess.run, [BASH, script.as_posix(), place.as_posix()], cwd=place, env=env, capture_output=True, text=True, encoding="utf-8",
        timeout=120,
    )
    assert made.returncode == 0, f"{script.name}: {made.stderr}"


async def _tell(script: Path, place: Path, engine: Engine) -> str | None:
    """What is wrong, if anything."""
    expected = _EXPECTED.search(script.read_text())
    assert expected, f"{script.name} does not say what it expects"
    await make_history(script, place)
    # The helper remembers where a copy started. Its own history knows it, too.
    start = git(place / "copy", "log", "-g", "--format=%H").splitlines()[-1]
    facts = await engine.ask("facts", limit=120, path=str(place / "copy"), target="main", **{"from": start})
    landed = facts["landed"]
    counts = [landed.get(name) for name in ("missing", "changed", "lines")]
    if landed["state"] != expected[1] or any(wanted and int(wanted) != count for wanted, count in zip(expected.groups()[1:], counts, strict=True)):
        said = "{} {}, {} changed, {} lines".format(landed["state"], *counts)
        return f"{script.stem}: should be {expected[0].removeprefix('# expects: ')}, is {said}"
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
