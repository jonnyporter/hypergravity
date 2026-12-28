"""Run explicitly with pytest -s. Only local stand-ins, even for the two program protocols."""

import asyncio
import json
import os
import time
import uuid
from typing import Any

import httpx
import pytest
from support.fake_hands import TEST_APP, Stage
from test_agent_early import coming, panel  # noqa: F401
from test_agents import Desk, desk  # noqa: F401

from hypergravity_server import no_project
from hypergravity_server.models import SessionSummary


def trial(style: str, scale: float) -> dict[str, Any]:
    email = "jane@example.com"

    def calls(pairs: list[tuple[str, str]], send: bool) -> list[Any]:
        steps = [dict(do="write", thing=thing, text=text) for thing, text in pairs]
        if send:
            steps.append(dict(do="press", thing="e19", stakes="sends"))
        if style == "single":
            return [("app_" + step.pop("do"), step, (1.5 if i else 3) * scale) for i, step in enumerate(steps)]
        args: dict[str, Any] = {"steps": steps}
        if style == "checked":
            args["then"] = (dict(name=f"Sent to {email}", say="The window says it was sent.") if send else
                            dict(thing="e17", value="Taxi", say="The notes say Taxi."))
        return [("app_do", args, 3 * scale)]

    return {"trial-fill": calls([("e6", "June"), ("e8", email), ("e9", "Berlin"), ("e10", "12"), ("e17", "Taxi")], False),
            "trial-send": calls([("e6", "Jane")], True), "close": 1.5 * scale}


@pytest.mark.parametrize("round", range(int(os.getenv("ROUNDS", "3"))))
@pytest.mark.parametrize("agent", ["codex", "claude"])
async def test_pair(panel: tuple[Desk, Stage, httpx.AsyncClient], monkeypatch: pytest.MonkeyPatch, agent: str, round: int) -> None:
    desk, stage, client = panel
    runner, programs = desk.runner, desk.notes_file.parent
    computer = runner.computer
    assert computer
    await runner.agents.settled()
    scale = float(os.getenv("SCALE", "1"))
    style = os.getenv("STYLE", "batch")
    fast = os.getenv("FAST") == "1"
    (programs / "start-seconds").write_text(str(2 * scale))
    (programs / "live-trial").write_text(json.dumps(trial(style, scale)))
    ask = computer.hands.ask

    async def delayed(do: str, **kwargs: Any) -> Any:
        if do in ("press", "write", "look") and kwargs.get("how") != "say":
            await asyncio.sleep(0.1 * scale)
        return await ask(do, **kwargs)

    monkeypatch.setattr(computer.hands, "ask", delayed)
    request = coming(desk, agent, workspace_path=no_project.WORK).model_dump()
    if fast:
        assert (await client.post("/api/models/ready", json={**request, "live": True})).json()["state"] == "starting"
    await asyncio.sleep(2.5 * scale)
    assert not stage.asked("look") and not desk.notes("first_look")
    stage.play("apps", front=TEST_APP)
    sent = time.time()
    if fast:
        made = await client.post("/api/slingshot", json={"ticket": str(uuid.uuid4()), "session": request, "content": "Fill the form"})
    else:
        made = await client.post("/api/sessions", json=request)
    assert made.is_success, made.text
    session = SessionSummary.model_validate(made.json())
    sid = session.id
    path = f"/api/sessions/{sid}/computer/front"
    if not fast:
        assert (await client.post(path, json={"app": "", "live": True})).json()["live"]
        await runner.handle_user_message(sid, "Fill the form")

    async def finish() -> None:
        task = runner._rt(sid).active_task
        if task:
            await asyncio.wait_for(task, timeout=30)
        assert await desk.done(session) == "completed"

    await finish()
    form = stage.things()
    assert [form[field] for field in ("Name", "Email", "City", "Amount", "Notes")] == [
        "June", "jane@example.com", "Berlin", "12", "Taxi",
    ]
    await asyncio.sleep(0.4)
    if fast:
        assert runner.early.pending(sid) and len(desk.notes("launch")) == 2
    stage.play("apps", front=TEST_APP)
    again = time.time()
    await runner.handle_user_message(sid, "Now send")
    async with asyncio.timeout(20):
        while not (pending := await runner.db.list_pending_approvals(sid)):
            await asyncio.sleep(0.01)
    assert not stage.did("sent") and "sends" in json.loads(pending[0].arguments_json)["stakes"]
    assert (await runner.resolve_approval(pending[0].id, "approve")).ok
    await finish()
    [sent_form] = stage.did("sent")
    assert sent_form["name"] == "Jane" and sent_form["to"] == "jane@example.com"
    assert len(desk.notes("closing_turn")) == (0 if style == "checked" else 2)
    rows = (computer.desk(sid).record.folder / "timing.jsonl").read_text().splitlines()
    assert len(rows) == 2
    for label, line, start in zip(("fill", "send"), rows, (sent, again)):
        row = json.loads(line)
        print("TIMING", agent, style, round, label, len(desk.notes("launch")),
              *(round_ms(row[event] - start) for event in ("prompt", "tool", "first", "last", "end")), flush=True)
    if fast:
        prompts = [pid for method, pid, _ in desk.notes("received") if method in ("user", "turn/start")]
        assert prompts == desk.notes("launch")[:2] and prompts[0] != prompts[1]
    assert not (await client.post(path, json={"app": None})).json()["live"]


def round_ms(seconds: float) -> int:
    return round(seconds * 1000)
