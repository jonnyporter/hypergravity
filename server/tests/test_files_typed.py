"""What a person typed is never gone without a word, whoever writes over it."""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from office import Office, git, needs_engine, office, own_surroundings
from test_agents import EVERYONE, Desk, desk

from hypergravity_server.files.merge import merge
from hypergravity_server.files.pages import Files, Place
from hypergravity_server.files.typed import taken_out
from hypergravity_server.models import SessionSummary

__all__ = ["desk", "office", "own_surroundings"]

NAMES = {"claude": "Claude Code", "codex": "Codex", "antigravity": "Antigravity"}


class Page:
    """An app with files of a session open, and what it hears."""

    def __init__(self, files: Files, session: SessionSummary) -> None:
        self.files, self.place = files, Place(session.workspace_path, session)
        self.events: list[dict[str, Any]] = []
        self.name = files.connect(self)

    async def send_json(self, event: dict[str, Any]) -> None:
        self.events.append(event)

    async def types(self, path: str, before: str, after: str) -> dict[str, Any]:
        """Opens the file, and writes something else instead of a piece of it."""
        opened = await self.files.open(self.place, path)
        assert before in opened["text"], opened["text"]
        text = opened["text"].replace(before, after, 1)
        saved = await self.files.save(self.place, path, text, opened["version"], None)
        assert saved["state"] == "saved", saved
        return saved

    async def watches(self, path: str) -> None:
        opened = await self.files.open(self.place, path)
        await self.files.watch(self.name, [(self.place, path, opened["version"])])

    async def hears(self, kind: str, seconds: float = 5) -> dict[str, Any]:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            for event in self.events:
                if event["type"] == kind:
                    self.events.remove(event)
                    return event
            await asyncio.sleep(0.01)
        raise AssertionError(f"Nobody said {kind}: {self.events}")

    async def dropped(self) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = (await self.files.dropped(self.place))["dropped"]
        return found


@pytest.fixture
async def files(office: Office) -> AsyncIterator[Files]:  # noqa: F811
    files = Files(office.desk.runner, office.keeper)
    await files.start()
    yield files
    await files.close()


@needs_engine
@pytest.mark.parametrize("agent", EVERYONE)
async def test_an_agent_writes_from_memory_over_what_somebody_typed(
    office: Office, files: Files, agent: str  # noqa: F811
) -> None:
    hello = office.repo / "hello.txt"
    hello.write_text("new\nold\n")
    git(office.repo, "add", "-A")
    git(office.repo, "commit", "-qm", "Hello")
    session = await office.desk.session(agent)
    page = Page(files, session)
    await page.types("hello.txt", "old\n", "typed by hand\nold\nand this = too\n")
    await page.watches("hello.txt")
    await office.writes(session)
    assert hello.read_text() == "new\n"

    changed = await page.hears("changed")
    assert (changed["by"], changed["who"]) == ("agent", NAMES[agent])
    told = await page.hears("dropped")
    assert (told["lines"], told["who"], told["path"]) == (["typed by hand", "and this = too"], NAMES[agent], "hello.txt")
    # The conversation hears it too, and whoever comes later can ask.
    assert (office.desk.event("dropped") or {})["id"] == told["id"]
    [one] = await page.dropped()
    assert {key: one[key] for key in ("id", "path", "lines", "who")} == {
        "id": told["id"], "path": "hello.txt", "lines": told["lines"], "who": NAMES[agent],
    }  # fmt: skip

    back = await files.bring_back(page.place, told["id"])
    assert back["state"] == "saved" and hello.read_text() == "new\ntyped by hand\nand this = too\n"
    assert (await page.hears("dropped"))["lines"] == [] and await page.dropped() == []
    # And they are not lost the next time either.
    await office.writes(session)
    assert (await page.hears("dropped"))["lines"] == ["typed by hand", "and this = too"]


@needs_engine
async def test_the_end_of_a_run_says_it_for_files_that_nobody_has_open(office: Office, files: Files) -> None:  # noqa: F811
    session = await office.desk.session("codex")
    page = Page(files, session)
    await files.new(page.place, "hello.txt", "new\n", is_folder=False)
    await page.types("hello.txt", "new\n", "new\ntyped = 1\nmoved = 2\n")
    # Somebody else changes it before the run. That was not Codex.
    await page.types("a.txt", "line 5\n", "line five\n")
    (office.repo / "a.txt").write_text((office.repo / "a.txt").read_text().replace("line five\n", ""))
    await office.writes(session)
    found = {one["path"]: one for one in await page.dropped()}
    assert (found["a.txt"]["lines"], found["a.txt"]["who"]) == (["line five"], None)
    assert (found["hello.txt"]["lines"], found["hello.txt"]["who"]) == (["typed = 1", "moved = 2"], "Codex")

    # In another file it is not gone. The agent put it there in the same run.
    await files.let_go(page.place, found["a.txt"]["id"])
    await files.bring_back(page.place, found["hello.txt"]["id"])
    assert await page.dropped() == []

    def move() -> None:
        (office.repo / "hello.txt").write_text("new\n")
        (office.repo / "other.py").write_text("def other():\n    typed = 1\n    moved = 2\n")

    office.desk.runner._rt(session.id).active_run_id = "run"
    await office.keeper.before_message(session, begins_run=True)
    await office.step(session, "run_command", '{"command": "mv"}', move)
    office.desk.runner._rt(session.id).active_run_id = None
    files.run_ended(session.id)
    assert await page.dropped() == []


@needs_engine
async def test_what_is_typed_outlives_the_helper(office: Office, files: Files) -> None:  # noqa: F811
    session = await office.desk.session("codex")
    await office.keeper.before_message(session, begins_run=True)
    page = Page(files, session)
    await page.types("a.txt", "line 3\n", "line 3\ntyped = 3\n")
    await files.close()
    again = Files(office.desk.runner, office.keeper)
    await again.start()
    later = Page(again, session)
    text = (office.repo / "a.txt").read_text()
    (office.repo / "a.txt").write_text(text.replace("typed = 3\n", ""))
    again.run_ended(session.id)
    [one] = await later.dropped()
    assert one["lines"] == ["typed = 3"]
    assert (await again.bring_back(later.place, one["id"]))["state"] == "saved"
    assert (office.repo / "a.txt").read_text() == text
    await again.close()


@needs_engine
async def test_what_counts_as_gone_and_what_does_not(office: Office, files: Files) -> None:  # noqa: F811
    session = await office.desk.session("codex")
    await office.keeper.before_message(session, begins_run=True)
    page, a = Page(files, session), office.repo / "a.txt"
    await page.types("a.txt", "line 3\n", "result = compute(first, 'second')\nif result:\n    done()\n")

    async def somebody(change: Any) -> list[str]:
        a.write_text(change(a.read_text()))
        files.run_ended(session.id)
        return [line for one in await page.dropped() for line in one["lines"]]

    # A formatter, another place, more in the same line.
    assert await somebody(lambda t: t.replace("(first, 'second')", '(\n    first,\n    "second",\n)')) == []
    assert await somebody(lambda t: t.replace("if result:\n    done()\n", "") + "    if result:\n        done()\n") == []
    # The person takes a line out. That is no news for them.
    await page.types("a.txt", "        done()\n", "")
    assert await somebody(lambda t: t.replace("line 9\n", "")) == []
    # Somebody else does.
    assert await somebody(lambda t: t.replace("    if result:\n", "")) == ["    if result:"]
    # Something else in its place. So the person has to decide.
    [one] = await page.dropped()
    await files.let_go(page.place, one["id"])
    await page.types("a.txt", "line 12\n", "timeout = 30\n")
    assert await somebody(lambda t: t.replace("timeout = 30\n", "timeout = 60\n")) == ["timeout = 30"]
    [one] = await page.dropped()
    before = a.read_text()
    clash = await files.bring_back(page.place, one["id"])
    assert clash["state"] == "clash" and clash["theirs"] == before == a.read_text()
    [place] = clash["places"]
    mine, theirs = (clash[side].split("\n") for side in ("mine", "theirs"))
    assert mine[place["mine"][0] - 1 :][: place["mine"][1]] == ["timeout = 30"]
    assert theirs[place["theirs"][0] - 1 :][: place["theirs"][1]] == ["timeout = 60"]
    # The person takes theirs in the end, or types it again. Then it is over as well.
    await page.types("a.txt", "timeout = 60\n", "timeout = 30\n")
    assert await page.dropped() == []

    # The whole file is gone, so the whole file comes back.
    text = a.read_text()
    a.unlink()
    files.run_ended(session.id)
    [one] = await page.dropped()
    assert "timeout = 30" in one["lines"]
    assert (await files.bring_back(page.place, one["id"]))["state"] == "saved" and a.read_text() == text


@needs_engine
async def test_the_first_message_gives_the_branch_a_name_and_nothing_is_held_back(
    office: Office, files: Files  # noqa: F811
) -> None:
    session = await office.copy()
    page, folder = Page(files, session), Path(session.workspace_path)
    opened = await files.open(page.place, "a.txt")
    await files.watch(page.name, [(page.place, "a.txt", opened["version"])])
    assert await office.desk.says(session, "Look at the dates") == "completed"
    assert git(folder, "branch", "--show-current") == "hyg/look-at-the-dates" != opened["branch"]
    text = opened["text"].replace("line 2\n", "typed = 2\n")
    saved = await files.save(page.place, "a.txt", text, opened["version"], None)
    assert saved["state"] == "saved"
    heard = await page.hears("changed")
    assert heard["changes"] == [{"line": 2, "count": 1, "lines": ["typed = 2"]}] and page.events == []
    # Another one is another one.
    git(folder, "switch", "-qc", "other")
    assert (await page.hears("branch"))["branch"] == "other"
    assert (await files.save(page.place, "a.txt", text + "x", saved["version"], None))["state"] == "other_branch"


def test_lines_come_back_to_their_place_whatever_else_was_done() -> None:
    chance = random.Random(4)
    number = asked = back = 0

    def plain(count: int) -> list[str]:
        kinds = ("", "}", "    return None", f"    a{chance.randrange(99)} = 1", f"def f{chance.randrange(99)}():")
        return [chance.choice(kinds) for _ in range(count)]

    end = time.monotonic() + 1.5
    while time.monotonic() < end:
        base, number = plain(chance.randrange(1, 40)), number + 1
        at = chance.randrange(len(base) + 1)
        piece = [f"typed_{number}_{line} = compute({line})" for line in range(chance.randrange(1, 5))]
        mine = base[:at] + piece + base[at + chance.choice([0, 0, 1]) :]
        gone = set(chance.sample(piece, chance.randrange(1, len(piece) + 1)))
        now = [line if chance.random() < 0.6 else "    " + line for line in mine if line not in gone]
        found = taken_out(base, mine, now or [""])
        assert set(found.lines) == gone, (base, mine, now)
        done = merge(found.without, found.mine, now or [""])
        if done.clashes:
            asked += 1
            continue
        back += 1
        assert [line.strip() for line in done.lines if "typed" in line] == piece, (base, mine, now, done.lines)
        assert not taken_out(found.base, now, now).lines
    # Most lines around it were moved in or stand there several times. That is when it has to ask.
    assert back > 500 and asked < back / 5, (back, asked)
