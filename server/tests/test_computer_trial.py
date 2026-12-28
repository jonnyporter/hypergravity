"""The trial: a model fills in a form from a file of the project, saves it, answers the sheet, and sends it after a yes.

The model is scripted, everything between it and the hands is real. It runs with the stand-in for the hands, and with the
real ones on our test app when they are built and somebody asks for it:

    HANDS_LIVE=1 python -m pytest tests/test_computer_trial.py

Then it touches only the window of the test app that it started itself, behind all others. The test app starts only while
nobody is at this Mac, and ends when somebody comes back; until then this trial is skipped. The record of the session with its
pictures stays in the folder that pytest keeps for the test.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import subprocess
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import pytest
from support.fake_hands import TEST_APP, Stage
from support.scripted_model import MODEL, ScriptedModel, Told

from hypergravity_server.agent import AgentRunner, ApprovalManager, QuestionManager, SessionBroadcaster
from hypergravity_server.computer.computer import Computer
from hypergravity_server.computer.hands import Hands
from hypergravity_server.db import Database

SOURCE = Path(__file__).resolve().parents[2] / "hands"
BUILT = SOURCE / ".build" / "debug"

EXPENSE = "Name: Jane Miller\nEmail: jane@example.com\nAmount: 125.50\nCategory: Food\n"
FIELDS = {"Name": "Jane Miller", "Email": "jane@example.com", "Amount": "125.50", "Category": "Food"}


def from_the_file(told: Told, name: str) -> str:
    found = re.search(rf"{name}: (.+)", told.results[0])
    assert found, told.results[0]
    return found[1]


SCRIPT = [
    ("read_file", {"path": "expense.txt"}),
    ("app_look", {"app": "Hands Test"}),
    lambda told: [("app_write", {"thing": told.number(f'field "{name}"'), "text": from_the_file(told, name)}) for name in list(FIELDS)[:3]],
    lambda told: [
        ("app_choose", {"thing": told.number('popup "Category"'), "option": from_the_file(told, "Category")}),
        ("app_press", {"thing": told.number('checkbox "Paid"')}),
        ("app_press", {"thing": told.number('button "Save…"')}),
    ],
    lambda told: ("app_write", {"thing": told.number('field "Save as"'), "text": "Lunch in Lisbon"}),
    lambda told: ("app_press", {"thing": told.number('button "Save"')}),
    lambda told: ("app_press", {"thing": told.number('button "Send"')}),
    "The expense is saved.",
]


class Played:
    """The app and the hands are only played."""

    is_real = False

    def __init__(self, folder: Path) -> None:
        self._stage = Stage(folder)
        self.hands = Hands(self._stage.program)

    async def form(self) -> dict[str, Any]:
        things = self._stage.things()
        return {**{name: things[name] for name in FIELDS}, "Paid": things["Paid"] == ["on"]}

    def did(self, what: str) -> list[dict[str, Any]]:
        return self._stage.did(what)

    async def was_in_front(self) -> bool:
        return False

    async def close(self) -> None:
        pass


class Real:
    """The real hands, and our test app, which says itself what happened in it."""

    is_real = True

    def __init__(self, app: asyncio.subprocess.Process) -> None:
        self._app = app
        self._said: list[dict[str, Any]] = []
        self._reading = asyncio.create_task(self._read())
        self.hands = Hands(BUILT / "hypergravity-hands", ["--with-parent", "--only", TEST_APP])

    @classmethod
    async def start(cls, *, may_be_in_front: bool = False) -> Real:
        packed = await asyncio.to_thread(subprocess.run, [SOURCE / "TestApp" / "bundle.sh", BUILT], capture_output=True, text=True, check=True)
        pipe = asyncio.subprocess.PIPE
        real = cls(await asyncio.create_subprocess_exec(packed.stdout.strip(), "--corner", "7", *(["--in-front"] if may_be_in_front else []), stdin=pipe, stdout=pipe))
        try:
            await real._until(lambda: real.did("ready") or real.did("somebody is here"), "the test app")
            if not real.did("ready"):
                pytest.skip("Somebody is at this Mac, or was a moment ago.")
            # macOS knows the name of the app a moment later.
            for _ in range(40):
                if any(app["is_running"] for app in (await real.hands.ask("apps", search="Hands Test"))["apps"]):
                    break
                await asyncio.sleep(0.05)
            if not (await real.hands.ask("permissions"))["accessibility"]:
                pytest.skip("macOS does not allow whoever runs this test to work in other apps.")
        except BaseException:
            await real.hands.close()
            await real.close()
            raise
        return real

    async def _read(self) -> None:
        assert self._app.stdout is not None
        while line := await self._app.stdout.readline():
            with contextlib.suppress(ValueError):
                self._said.append(json.loads(line))

    async def _until(self, true: Callable[[], Any], what: str) -> Any:
        for _ in range(500):
            if found := true():
                return found
            await asyncio.sleep(0.02)
        raise AssertionError(f"Waited in vain for {what}: {self._said[-5:]}")

    async def _state(self) -> dict[str, Any]:
        self._said = [said for said in self._said if "state" not in said]
        assert self._app.stdin is not None
        self._app.stdin.write(b'{"do": "state"}\n')
        return (await self._until(lambda: [said["state"] for said in self._said if "state" in said], "its state"))[0]

    async def form(self) -> dict[str, Any]:
        form = (await self._state())["form"]
        # What the app itself knows, not only what stands in its fields.
        known = {name: form["known"].get(name) for name in ("Name", "Email", "Amount")}
        return {**known, "Category": form["category"], "Paid": bool(form["paid"])}

    def did(self, what: str) -> list[dict[str, Any]]:
        return [said for said in self._said if said.get("did") == what]

    async def was_in_front(self) -> bool:
        return bool((await self._state())["active"])

    async def close(self) -> None:
        """It ends with its input. If it doesn't, it is ended."""
        assert self._app.stdin is not None
        self._app.stdin.close()
        try:
            await asyncio.wait_for(self._app.wait(), 3)
        except TimeoutError:
            self._app.kill()
            await self._app.wait()
        await self._reading


def is_built() -> bool:
    return all((BUILT / name).is_file() for name in ("hypergravity-hands", "HandsTestApp"))


@pytest.fixture(
    params=["played", pytest.param("real", marks=pytest.mark.skipif(
        os.environ.get("HANDS_LIVE") != "1" or not is_built(), reason="Only with HANDS_LIVE=1, and when the hands and the test app are built"
    ))]
)  # fmt: skip
async def stand(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator[Played | Real]:
    made = Played(tmp_path / "hands") if request.param == "played" else await Real.start()
    yield made
    await made.hands.close()
    await made.close()


class Trial:
    """The conversation in which it happens, and somebody who reads the questions."""

    def __init__(self, runner: AgentRunner, computer: Computer, session: str) -> None:
        self.runner, self.computer, self.session = runner, computer, session
        self.events: list[dict[str, Any]] = []
        runner.broadcaster.connect(session, self)  # type: ignore[arg-type]

    async def send_json(self, event: dict[str, Any]) -> None:
        self.events.append(json.loads(json.dumps(event)))

    async def until(self, true: Callable[[], Any], what: str) -> Any:
        for _ in range(3_000):
            if found := true():
                return found
            await asyncio.sleep(0.01)
        raise AssertionError(f"Waited in vain for {what}: {self.events[-4:]}")

    @property
    def approvals(self) -> list[dict[str, Any]]:
        return [event["approval"] for event in self.events if event["type"] == "approval_required"]

    async def asked(self, number: int) -> dict[str, Any]:
        """Waits for the question with this number. If the work ends before it, the answers of the tools say why."""
        await self.until(lambda: len(self.approvals) >= number or self.last_run() is not None, f"question {number}")
        assert len(self.approvals) >= number, [call.output for call in await self.calls()]
        return self.approvals[number - 1]

    async def says(self, decision: str, number: int) -> None:
        assert (await self.runner.resolve_approval((await self.asked(number))["id"], decision)).ok

    def last_run(self) -> dict[str, Any] | None:
        return next((event["last_run"] for event in self.events if event.get("state") == "idle"), None)

    async def calls(self) -> list[Any]:
        return [call for message in await self.runner.db.list_messages(self.session) for call in message.tool_calls]


@pytest.fixture
async def trial(stand: Played | Real, tmp_path: Path) -> AsyncIterator[Trial]:
    folder = tmp_path / "project"
    folder.mkdir()
    (folder / "expense.txt").write_text(EXPENSE)
    db = Database(tmp_path / "trial.db")
    await db.init()
    runner = AgentRunner(
        db=db, lmstudio=ScriptedModel(*SCRIPT), broadcaster=SessionBroadcaster(), approvals=ApprovalManager(), questions=QuestionManager()
    )
    computer = runner.computer = Computer(tmp_path / "computer", stand.hands)
    computer.broadcast, computer.stop_session = runner.broadcaster.broadcast, runner.stop
    session = await db.create_session(title="Expense", workspace_path=str(folder), model_id=MODEL, agent_mode="agent")
    computer.switch(session.id, True)
    yield Trial(runner, computer, session.id)
    await runner.shutdown()
    await computer.close()


@pytest.mark.parametrize("answer", ["approve", "reject"])
async def test_a_form_from_a_file(stand: Played | Real, trial: Trial, answer: str) -> None:
    await trial.runner.handle_user_message(trial.session, "Enter the expense from expense.txt, save it as Lunch in Lisbon and send it")
    assert json.loads((await trial.asked(1))["arguments_json"])["title"] == "Use Hands Test?"
    await trial.says("approve_session", 1)

    # Everything is filled in and saved, and it stops before the one step that can't be taken back.
    question = json.loads((await trial.asked(2))["arguments_json"])
    assert (question["kind"], question["title"], question["stakes"]) == ("step", "Press Send in Hands Test?", ["sends"])
    shown = {field["name"]: field["value"] for field in question["fields"]}
    assert {name: shown[name] for name in FIELDS} == FIELDS and shown["Paid"] == "on"
    assert await stand.form() == {**FIELDS, "Paid": True}
    assert [saved["as"] for saved in stand.did("saved")] == ["Lunch in Lisbon"]
    record = trial.computer.desk(trial.session).record
    if (await trial.computer.permissions())["screen"]:
        picture = record.file(question["picture"])
        assert picture is not None and picture.read_bytes()[:2] == b"\xff\xd8"
        assert picture.stat().st_size > (10_000 if stand.is_real else 100)
        left, top, width, height = question["frame"]
        assert 0 <= left < left + width <= 1 and 0 <= top < top + height <= 1
    await asyncio.sleep(0.3)
    assert not stand.did("sent") and trial.computer.state(trial.session)["waits_for"] == "yes"

    await trial.says(answer, 2)
    last_run = await trial.until(trial.last_run, "the end")
    calls = await trial.calls()
    assert last_run["outcome"] == "completed", [call.output for call in calls]
    # The app itself says what was really sent, and that it was sent once.
    sent = [(one["to"], one["name"], one["amount"]) for one in stand.did("sent")]
    assert sent == ([("jane@example.com", "Jane Miller", "125.50")] if answer == "approve" else [])
    assert [call.status for call in calls] == ["completed"] * 10 + ["completed" if answer == "approve" else "rejected"]
    steps = record.steps()
    assert [step["call"] for step in steps] == [call.id for call in calls[1:]]
    assert steps[-1]["asked"]["answer"] == answer and steps[-1]["why"] == (None if answer == "approve" else "declined")
    # Nothing took the screen from the person.
    assert not [step for step in steps if "came_to_front" in step["notes"]] and not await stand.was_in_front()
