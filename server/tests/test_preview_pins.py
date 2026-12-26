"""Tests for preview pin delivery, secret scrubbing, vision gating, and Work.proof."""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from hypergravity_server.agent import (
    MODE_INSTRUCTIONS,
    AgentRunner,
    ApprovalManager,
    QuestionManager,
    SessionBroadcaster,
)
from hypergravity_server.agents.run import catching_up, run_agent
from hypergravity_server.agents.turn import Ending
from hypergravity_server.conversation import pin_images, told_pins, write_out
from hypergravity_server.db import Database, utc_now
from hypergravity_server.files.hiding import Values
from hypergravity_server.files.net import Nets
from hypergravity_server.lmstudio import LMStudioClient, StreamEvent
from hypergravity_server.models import (
    MAX_PREVIEW_PINS,
    ChatMessage,
    LastRun,
    PreviewPin,
    ProofStatus,
    QueuedSteer,
    SessionSummary,
)
from hypergravity_server.work import Facts, Now, ProofRecord, WorkRecord, work_of

SECRET = "sk_live_pinsecretvalue987654"
SECOND_SECRET = "AKIAIOSFODNN7EXAMPLE"
PNG_CROP = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n\x00\x00").decode("ascii")
JPEG_CROP = "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQ=="


class _Listener:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.events.append(payload)


class _QuietLM(LMStudioClient):
    def __init__(self) -> None:
        super().__init__(base_url="http://127.0.0.1:9")
        self.seen_messages: list[list[dict[str, Any]]] = []
        self.is_vision = True

    async def get_loaded_models(self) -> list[str]:
        return ["local-model"]

    async def is_model_loaded(self, model_id: str, context_length: int = 32768) -> bool:
        return True

    async def list_models(self) -> list[Any]:
        from hypergravity_server.models import ModelInfo

        return [
            ModelInfo(
                id="local-model",
                display_name="Local",
                is_vision=self.is_vision,
                loaded=True,
            )
        ]

    async def stream_chat_completion(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.7,
    ) -> AsyncIterator[StreamEvent]:
        self.seen_messages.append(messages)
        yield StreamEvent(kind="content_delta", text="Done.")
        yield StreamEvent(kind="done", finish_reason="stop")


class _FakeDriver:
    def __init__(self) -> None:
        self.ref: str | None = "drv-1"
        self.prompts: list[tuple[str, list[str]]] = []

    async def open(self) -> None:
        return None

    async def prompt(self, text: str, images: list[str]) -> Ending:
        self.prompts.append((text, list(images)))
        return Ending(outcome="completed")

    async def close(self) -> None:
        return None


def _pin(index: int = 1, **more: Any) -> PreviewPin:
    data: dict[str, Any] = {
        "id": f"pin_{index}",
        "kind": "dom",
        "label": f"The button Save, Checkout.tsx:{40 + index}",
        "source_file": "src/Checkout.tsx",
        "source_line": 40 + index,
        "selector": f"footer > button.save-{index}",
        "role": "button",
        "text": "Save",
        "rect": [312, 640, 96, 44],
        "image_data_url": None,
    }
    data.update(more)
    return PreviewPin.model_validate(data)


def _session(outcome: str | None = "completed", **more: Any) -> SessionSummary:
    run = None if outcome is None else LastRun(outcome=outcome, ended_at="2026-12-26T02:14:00Z")  # type: ignore[arg-type]
    data: dict[str, Any] = {
        "id": "s1",
        "title": "Checkout flow",
        "workspace_path": "/work/harbor",
        "agent_mode": "agent",
        "model_id": "local-model",
        "created_at": "2026-12-26T02:00:00Z",
        "updated_at": "2026-12-26T02:14:00Z",
        "message_count": 0 if outcome is None else 2,
        "last_run": run,
    }
    data.update(more)
    return SessionSummary(**data)


def _msg(role: str = "user", content: str = "Make it indigo", **more: Any) -> ChatMessage:
    return ChatMessage(
        id="m1",
        session_id="s1",
        role=role,  # type: ignore[arg-type]
        content=content,
        created_at=utc_now(),
        **more,
    )


async def _make_runner(tmp_path: Path, *, with_secret: bool = True) -> tuple[AgentRunner, Path, _Listener, _QuietLM]:
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    if with_secret:
        (project / ".env").write_text(
            f"STRIPE_SECRET_KEY={SECRET}\nAWS_ACCESS_KEY_ID={SECOND_SECRET}\n",
            encoding="utf-8",
        )
    db = Database(tmp_path / "test.db")
    await db.init()
    lm = _QuietLM()
    broadcaster = SessionBroadcaster()
    runner = AgentRunner(
        db=db,
        lmstudio=lm,
        broadcaster=broadcaster,
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    listener = _Listener()
    return runner, project, listener, lm


async def _wait_idle(runner: AgentRunner, session_id: str) -> None:
    for _ in range(400):
        if not runner.is_running(session_id):
            await runner.closed()
            return
        await asyncio.sleep(0.01)
    raise AssertionError("Runner stayed active too long.")


async def test_handle_user_message_begins_nets_scrubs_and_caps_pins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner, project, listener, lm = await _make_runner(tmp_path)
    try:
        session = await runner.db.create_session(
            session_id="s1", title="Pay", workspace_path=str(project), model_id="local-model"
        )
        runner.broadcaster.connect(session.id, listener)  # type: ignore[arg-type]

        order: list[str] = []
        orig_begin = runner.nets.begin
        orig_add = runner.db.add_message
        orig_broadcast = runner.broadcaster.broadcast

        async def spy_begin(sid: str, *folders: str, **kwargs: Any) -> None:
            order.append("begin")
            await orig_begin(sid, *folders, **kwargs)

        async def spy_add(msg: ChatMessage, **kwargs: Any) -> ChatMessage | None:
            if msg.role == "user":
                order.append("add")
                assert msg.pins
                assert SECRET not in msg.pins[0].model_dump_json()
            return await orig_add(msg, **kwargs)

        async def spy_broadcast(sid: str, event: dict[str, Any]) -> None:
            if event.get("type") == "message_created" and event.get("message", {}).get("role") == "user":
                order.append("broadcast")
                assert SECRET not in json.dumps(event["message"]["pins"])
            await orig_broadcast(sid, event)

        monkeypatch.setattr(runner.nets, "begin", spy_begin)
        monkeypatch.setattr(runner.db, "add_message", spy_add)
        monkeypatch.setattr(runner.broadcaster, "broadcast", spy_broadcast)

        dirty_pin = {
            "id": f"pin_{SECRET}",
            "kind": "dom",
            "label": f"Button {SECRET}",
            "source_file": f"src/{SECRET}.tsx",
            "source_line": 41,
            "selector": f'[data-key="{SECRET}"]',
            "role": f"role_{SECRET}",
            "text": f"Copy {SECRET}",
            "rect": [10, 20, 100, 40],
            "image_data_url": PNG_CROP,
        }
        bad_crop_pin = _pin(2, image_data_url=f"Bearer {SECRET}")
        extra_pins = [_pin(i) for i in range(3, MAX_PREVIEW_PINS + 4)]

        await runner.handle_user_message(
            session.id,
            f"Rotate {SECRET}",
            pins=[dirty_pin, bad_crop_pin, *extra_pins],
        )
        await _wait_idle(runner, session.id)

        assert order[:3] == ["begin", "add", "broadcast"]
        messages = await runner.db.list_messages(session.id)
        user_msg = messages[0]
        assert len(user_msg.pins) == MAX_PREVIEW_PINS
        assert user_msg.content == f"Rotate {SECRET}"

        saved_first = user_msg.pins[0]
        assert saved_first.id == "pin_(hidden: STRIPE_SECRET_KEY)"
        assert saved_first.label == "Button (hidden: STRIPE_SECRET_KEY)"
        assert saved_first.text == "Copy (hidden: STRIPE_SECRET_KEY)"
        assert saved_first.selector == '[data-key="(hidden: STRIPE_SECRET_KEY)"]'
        assert saved_first.source_file == "src/(hidden: STRIPE_SECRET_KEY).tsx"
        assert saved_first.role == "role_(hidden: STRIPE_SECRET_KEY)"
        assert saved_first.image_data_url == PNG_CROP
        assert user_msg.pins[1].image_data_url == "Bearer (hidden: STRIPE_SECRET_KEY)"

        created = next(
            ev for ev in listener.events if ev["type"] == "message_created" and ev["message"]["role"] == "user"
        )
        assert SECRET not in json.dumps(created["message"]["pins"])
        assert created["message"]["pins"][0]["image_data_url"] == PNG_CROP

        sent = lm.seen_messages[0][1]["content"]
        assert isinstance(sent, list)
        text_part = sent[0]["text"]
        assert "Pointed items from Preview:" in text_part
        assert "(hidden: STRIPE_SECRET_KEY)" in text_part
        assert [part["image_url"]["url"] for part in sent if part["type"] == "image_url"] == [PNG_CROP]
    finally:
        await runner.shutdown()


async def test_handle_user_message_rejects_bad_pin_and_omits_when_scan_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner, project, listener, _ = await _make_runner(tmp_path)
    try:
        session = await runner.db.create_session(
            session_id="s1", title="Pay", workspace_path=str(project), model_id="local-model"
        )
        runner.broadcaster.connect(session.id, listener)  # type: ignore[arg-type]

        await runner.handle_user_message(session.id, "Check this", pins=[{"rect": [1, 2]}])
        assert not runner.is_running(session.id)
        assert await runner.db.list_messages(session.id) == []
        assert any(
            ev["type"] == "error" and ev["message"] == "Invalid preview pin field: rect."
            for ev in listener.events
        )

        # Fail-closed on invalid pin without echoing raw input values.
        listener.events.clear()
        await runner.handle_user_message(
            session.id,
            "Bad",
            pins=[{"kind": "canvas", "label": f"Token {SECRET}", "text": SECRET, "image_data_url": PNG_CROP}],
        )
        bad_err = next(ev for ev in listener.events if ev["type"] == "error")
        assert bad_err["message"] == "Invalid preview pin field: kind."
        assert SECRET not in bad_err["message"]
        assert PNG_CROP not in bad_err["message"]

        async def fail_begin(sid: str, *folders: str) -> None:
            raise OSError("disk read failed")

        monkeypatch.setattr(runner.nets, "begin", fail_begin)
        await runner.handle_user_message(
            session.id,
            "Check this",
            pins=[_pin(1, label=f"Secret {SECRET}")],
        )
        await _wait_idle(runner, session.id)
        saved = (await runner.db.list_messages(session.id))[0]
        assert saved.pins == []

        # Pins-only user message closes the reserved run cleanly instead of saving an empty turn.
        listener.events.clear()
        count_before = len(await runner.db.list_messages(session.id))
        await runner.handle_user_message(session.id, "", pins=[_pin(2, label=f"Secret {SECRET}")])
        assert not runner.is_running(session.id)
        messages_after = await runner.db.list_messages(session.id)
        assert len(messages_after) == count_before
        assert len([m for m in messages_after if m.role == "user"]) == 1
        ended = await runner.db.get_session(session.id)
        assert ended is not None and ended.last_run is not None and ended.last_run.outcome == "error"
        assert any(ev["type"] == "error" and "preview pins" in ev["message"] for ev in listener.events)
    finally:
        await runner.shutdown()


async def test_handle_steer_and_drain_steers_scrub_and_preserve_pins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner, project, listener, _ = await _make_runner(tmp_path)
    try:
        session = await runner.db.create_session(
            session_id="s1", title="Steer", workspace_path=str(project), model_id="local-model"
        )
        runner.broadcaster.connect(session.id, listener)  # type: ignore[arg-type]

        dirty_pin = _pin(
            1,
            id=f"pin_{SECRET}",
            label=f"Label {SECRET}",
            text=f"Text {SECRET}",
            selector=f"#{SECRET}",
            source_file=f"src/{SECRET}.tsx",
            image_data_url=JPEG_CROP,
        )

        # Idle steer delegates to handle_user_message with pins.
        await runner.handle_steer(session.id, "Start here", pins=[dirty_pin])
        await _wait_idle(runner, session.id)
        first = (await runner.db.list_messages(session.id))[0]
        assert first.role == "user"
        assert first.pins and SECRET not in first.pins[0].model_dump_json()
        assert first.pins[0].image_data_url == JPEG_CROP

        # Active queued steer with pins only (empty text and images).
        rt = runner._rt(session.id)
        rt.active_run_id = "run-active"
        listener.events.clear()
        await runner.handle_steer(session.id, "", mode="queue", pins=[dirty_pin])
        queued = next(ev for ev in listener.events if ev["type"] == "steer_queued")
        assert len(queued["steer"]["pins"]) == 1
        assert SECRET not in json.dumps(queued["steer"]["pins"])
        assert queued["steer"]["pins"][0]["image_data_url"] == JPEG_CROP
        restored = runner.get_queued_steers(session.id)[0].model_dump()
        assert restored["pins"] == queued["steer"]["pins"]

        # Invalid pin on steer sends error without raw values and does not queue.
        queue_len = len(rt.steer_queue)
        listener.events.clear()
        await runner.handle_steer(
            session.id,
            "Bad",
            mode="queue",
            pins=[{"kind": "canvas", "label": f"Token {SECRET}", "text": SECRET, "image_data_url": PNG_CROP}],
        )
        assert len(rt.steer_queue) == queue_len
        steer_err = next(ev for ev in listener.events if ev["type"] == "error")
        assert steer_err["message"] == "Invalid preview pin field: kind."
        assert SECRET not in steer_err["message"]
        assert PNG_CROP not in steer_err["message"]

        drained = await runner._drain_steers(session.id)
        assert len(drained) == 1
        assert drained[0].role == "steer"
        assert drained[0].pins[0].label == "Label (hidden: STRIPE_SECRET_KEY)"
        assert drained[0].pins[0].text == "Text (hidden: STRIPE_SECRET_KEY)"
        assert drained[0].pins[0].selector == "#(hidden: STRIPE_SECRET_KEY)"
        assert drained[0].pins[0].source_file == "src/(hidden: STRIPE_SECRET_KEY).tsx"
        assert drained[0].pins[0].image_data_url == JPEG_CROP
        assert rt.steer_pins == {}

        applied = next(ev for ev in listener.events if ev["type"] == "steer_applied")
        assert SECRET not in json.dumps(applied["message"]["pins"])

        # Cancelling a queued steer removes its stored pins.
        await runner.handle_steer(session.id, "Temp", mode="queue", pins=[dirty_pin])
        temp_steer_id = rt.steer_queue[0].id
        assert temp_steer_id in rt.steer_pins
        assert await runner.cancel_steer(session.id, temp_steer_id) is True
        assert temp_steer_id not in rt.steer_pins

        # Fail-closed when scan fails on a pins-only steer even while nets still knows the session.
        assert runner.nets.knows(session.id)

        async def fail_begin(sid: str, *folders: str) -> None:
            raise OSError("scan failed")

        monkeypatch.setattr(runner.nets, "begin", fail_begin)
        listener.events.clear()
        await runner.handle_steer(session.id, "", mode="queue", pins=[_pin(3)])
        assert rt.steer_queue == []
        assert any(ev["type"] == "error" for ev in listener.events)

        # Pins-only steer already queued is cancelled (not saved empty) if _drain_steers scan fails.
        fake_steer = QueuedSteer(id="st-only-pin", content="", mode="queue", created_at=utc_now())
        rt.steer_queue.append(fake_steer)
        rt.steer_pins[fake_steer.id] = [_pin(4, label=f"Secret {SECRET}")]
        keeper_calls: list[str] = []

        class _FakeKeeper:
            def record_of(self, sid: str) -> Any:
                return None

            def take_by_hand(self, sid: str) -> list[str]:
                keeper_calls.append(sid)
                return ["src/App.tsx"]

            async def before_message(self, sess: SessionSummary, *, begins_run: bool) -> None:
                return None

            async def noted(self, sid: str, is_noted: bool) -> None:
                return None

        runner.keeper = _FakeKeeper()  # type: ignore[assignment]
        listener.events.clear()
        msg_count_before = len(await runner.db.list_messages(session.id))
        drained_failed = await runner._drain_steers(session.id)
        assert drained_failed == []
        assert len(await runner.db.list_messages(session.id)) == msg_count_before
        assert keeper_calls == []
        assert any(ev["type"] == "steer_cancelled" and ev["steer_id"] == "st-only-pin" for ev in listener.events)
        assert any(ev["type"] == "error" and "preview pins" in ev["message"] for ev in listener.events)
        assert rt.steer_pins == {}

        # When a pins-only steer is skipped before a kept steer, by_hand moves to the kept steer.
        kept_steer = QueuedSteer(id="st-kept", content="Keep going", mode="queue", created_at=utc_now())
        rt.steer_queue.extend([fake_steer, kept_steer])
        rt.steer_pins[fake_steer.id] = [_pin(5)]
        listener.events.clear()
        drained_mixed = await runner._drain_steers(session.id)
        assert [m.content for m in drained_mixed] == ["Keep going"]
        assert drained_mixed[0].by_hand == ["src/App.tsx"]
        assert keeper_calls == [session.id]
        assert any(ev["type"] == "steer_cancelled" and ev["steer_id"] == "st-only-pin" for ev in listener.events)
        runner.keeper = None
        rt.active_run_id = None
    finally:
        await runner.shutdown()


def test_told_pins_and_vision_gating() -> None:
    assert told_pins(_msg()) == ""
    assert pin_images(_msg()) == []

    dom_pin = _pin(1, label="Save\u202e\nbutton", text="Save", image_data_url=PNG_CROP)
    sim_pin = _pin(
        2,
        kind="simulator",
        label="",
        source_file=None,
        source_line=None,
        selector=None,
        role="button",
        text="Pay",
        rect=[12.5, 40, 100, 44],
        image_data_url=JPEG_CROP,
    )
    bad_pin = _pin(3, label="Bad crop", image_data_url="https://evil.example/pixel.png")
    fake_data_pin = _pin(4, label="Fake crop", image_data_url=f"data:image/jpeg;base64,{SECOND_SECRET}")

    msg = _msg(
        content="Align these",
        image_data_urls=["data:image/png;base64,AA"],
        pins=[dom_pin, sim_pin, bad_pin, fake_data_pin],
    )
    rendered = told_pins(msg)
    assert rendered.startswith("Pointed items from Preview:\n")
    assert "\\u202e" in rendered and "\\n" in rendered
    assert '"src/Checkout.tsx":41' in rendered
    assert "Simulator point (simulator" in rendered
    assert "rect=[12.5, 40, 100, 44]" in rendered
    assert pin_images(msg) == [PNG_CROP, JPEG_CROP]

    vision_msgs = write_out(_session(), [msg], modes=MODE_INSTRUCTIONS, room=32768, is_vision=True)
    content = vision_msgs[1]["content"]
    assert isinstance(content, list)
    # Without instructions or catalog, write_out puts the <session> note in content[0].
    assert [p["type"] for p in content] == ["text", "text", "image_url", "image_url", "image_url"]
    assert "Pointed items from Preview:" in content[1]["text"]
    assert [p["image_url"]["url"] for p in content if p["type"] == "image_url"] == [
        "data:image/png;base64,AA",
        PNG_CROP,
        JPEG_CROP,
    ]

    blind_msgs = write_out(_session(), [msg], modes=MODE_INSTRUCTIONS, room=32768, is_vision=False)
    blind_text = blind_msgs[1]["content"]
    assert isinstance(blind_text, str)
    assert "Pointed items from Preview:" in blind_text
    assert "[Omitted 3 image(s): active model does not support vision]" in blind_text

    # Hand-over history carries told_pins and scrubs secrets inside it.
    prior_pin = _pin(1, label=f"Header {SECRET}")
    caught = catching_up(
        [_msg(content="Earlier", pins=[prior_pin])],
        None,
        scrub=lambda text: text.replace(SECRET, "(hidden: KEY)"),
    )
    assert "Pointed items from Preview:" in caught
    assert "(hidden: KEY)" in caught and SECRET not in caught


async def test_run_agent_prompt_includes_told_pins_and_valid_crops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner, project, _, _ = await _make_runner(tmp_path, with_secret=False)
    driver = _FakeDriver()

    async def fake_driver(agent_id: str, turn: Any, ref: str | None) -> _FakeDriver:
        return driver

    monkeypatch.setattr(runner.agents, "driver", fake_driver)
    try:
        session = await runner.db.create_session(
            session_id="s1",
            title="External",
            workspace_path=str(project),
            agent_id="claude",
            model_id="default",
        )
        await runner.db.add_message(
            _msg(
                content="Adjust spacing",
                image_data_urls=["data:image/png;base64,AA"],
                pins=[
                    _pin(1, image_data_url=PNG_CROP),
                    _pin(2, image_data_url="https://evil.example/tracker.png"),
                ],
            )
        )
        await run_agent(runner, session, "run-1")
        assert len(driver.prompts) == 1
        prompt_text, images = driver.prompts[0]
        assert "Pointed items from Preview:" in prompt_text
        assert "Adjust spacing" in prompt_text
        assert images == ["data:image/png;base64,AA", PNG_CROP]
    finally:
        await runner.shutdown()


async def test_nets_events_scrubs_pins_and_pins_json_on_user_steer_and_assistant(
    tmp_path: Path,
) -> None:
    project = tmp_path / "app"
    project.mkdir()
    (project / ".env").write_text(f"STRIPE_SECRET_KEY={SECRET}\n", encoding="utf-8")

    nets = Nets()
    await nets.begin("s1", str(project))

    dirty_pins = [
        {
            "id": f"pin_{SECRET}",
            "kind": "dom",
            "label": f"Save {SECRET}",
            "role": f"role_{SECRET}",
            "text": f"Token {SECRET}",
            "selector": f'[data-secret="{SECRET}"]',
            "source_file": f"src/{SECRET}.tsx",
            "image_data_url": PNG_CROP,
        },
        {
            "id": "p_bad",
            "kind": "dom",
            "label": "Bad image",
            "image_data_url": f"Bearer {SECRET}",
        },
        {
            "id": "p_future",
            "kind": "canvas",
            "label": f"Future {SECRET}",
        },
    ]

    user_event = {
        "type": "message_created",
        "message": {
            "role": "user",
            "content": f"User typed {SECRET}",
            "pins": dirty_pins,
            "pins_json": json.dumps(dirty_pins),
        },
    }
    out_user = list(nets.events("s1", user_event))[0]
    assert out_user["message"]["content"] == f"User typed {SECRET}"
    assert SECRET not in json.dumps(out_user["message"]["pins"])
    assert SECRET not in out_user["message"]["pins_json"]
    assert out_user["message"]["pins"][0]["id"] == "pin_(hidden: STRIPE_SECRET_KEY)"
    assert out_user["message"]["pins"][0]["image_data_url"] == PNG_CROP
    assert out_user["message"]["pins"][1]["image_data_url"] == "Bearer (hidden: STRIPE_SECRET_KEY)"
    assert out_user["message"]["pins"][2] == {"id": "p_future", "kind": "canvas", "label": "Future (hidden: STRIPE_SECRET_KEY)"}
    # Original input event is not mutated.
    assert SECRET in user_event["message"]["pins"][0]["label"]

    steer_queued = {
        "type": "steer_queued",
        "steer": {"id": "st1", "content": f"Steer {SECRET}", "pins": dirty_pins},
    }
    out_queued = list(nets.events("s1", steer_queued))[0]
    assert out_queued["steer"]["content"] == f"Steer {SECRET}"
    assert SECRET not in json.dumps(out_queued["steer"]["pins"])

    steer_applied = {
        "type": "steer_applied",
        "steer_id": "st1",
        "message": {"role": "steer", "content": f"Steer {SECRET}", "pins": dirty_pins},
    }
    out_applied = list(nets.events("s1", steer_applied))[0]
    assert SECRET not in json.dumps(out_applied["message"]["pins"])

    assistant_event = {
        "type": "turn_completed",
        "message": {"role": "assistant", "content": "ok", "pins": dirty_pins},
    }
    out_assistant = list(nets.events("s1", assistant_event))[0]
    assert SECRET not in json.dumps(out_assistant["message"]["pins"])
    assert out_assistant["message"]["pins"][0]["id"] == "pin_(hidden: STRIPE_SECRET_KEY)"
    assert out_assistant["message"]["pins"][0]["image_data_url"] == PNG_CROP

    # Global shared secrets still scrub user/steer pins before nets.begin() runs.
    shared = Values()
    shared.learn(".env", f"AWS_ACCESS_KEY_ID={SECOND_SECRET}\n")
    unbegun = Nets(shared=shared)
    global_event = {
        "type": "message_created",
        "message": {
            "role": "user",
            "content": f"Keep {SECOND_SECRET}",
            "pins": [{"id": f"p_{SECOND_SECRET}", "label": SECOND_SECRET}],
        },
    }
    out_global = list(unbegun.events("s-new", global_event))[0]
    assert out_global["message"]["content"] == f"Keep {SECOND_SECRET}"
    assert SECOND_SECRET not in json.dumps(out_global["message"]["pins"])


async def test_stale_net_scan_failure_fresh_values_and_missing_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner, project, listener, _ = await _make_runner(tmp_path)
    try:
        session = await runner.db.create_session(
            session_id="s1", title="Fresh", workspace_path=str(project), model_id="local-model"
        )
        runner.broadcaster.connect(session.id, listener)  # type: ignore[arg-type]

        # Prime the net so nets.knows(session.id) is already True.
        await runner.nets.begin(session.id, str(project))
        assert runner.nets.knows(session.id)

        rotated = "sk_live_rotatedsecret123456"
        subdir = project / "apps" / "web"
        subdir.mkdir(parents=True)
        (subdir / ".env").write_text(f"WEB_KEY={rotated}\n", encoding="utf-8")

        # Fail rescan while nets.knows is True: handle_user_message must fail closed.
        orig_begin = runner.nets.begin

        async def fail_begin(sid: str, *folders: str) -> None:
            raise OSError("new folder unreadable")

        monkeypatch.setattr(runner.nets, "begin", fail_begin)
        await runner.handle_user_message(
            session.id,
            "With text",
            pins=[_pin(1, label=f"Key {rotated}")],
        )
        await _wait_idle(runner, session.id)
        after_fail = [m for m in await runner.db.list_messages(session.id) if m.role == "user"][-1]
        assert after_fail.content == "With text"
        assert after_fail.pins == []

        # Restore _learn_keys and verify missing record.project does not break scanning workspace_path.
        monkeypatch.setattr(runner.nets, "begin", orig_begin)
        missing_dir = tmp_path / "gone-project"

        class _MissingProjectKeeper:
            def record_of(self, sid: str) -> Any:
                return WorkRecord(project=str(missing_dir))

            def take_by_hand(self, sid: str) -> list[str]:
                return []

            async def before_message(self, sess: SessionSummary, *, begins_run: bool) -> None:
                return None

            async def noted(self, sid: str, is_noted: bool) -> None:
                return None

            @property
            def lander(self) -> Any:
                class _Lander:
                    async def made_ready(self, sess: SessionSummary) -> SessionSummary:
                        return sess

                return _Lander()

        runner.keeper = _MissingProjectKeeper()  # type: ignore[assignment]
        assert await runner._learn_keys(session) is True
        runner.keeper = None

        # When pending line comments exist, _refresh_comment_nets returning None drops pins.
        await runner.db.add_line_comment(session.id, path="src/a.py", line=1, body="Note")

        async def fail_refresh(sess: SessionSummary, *, skip_begin: bool = False) -> Values | None:
            return None

        monkeypatch.setattr(runner, "_refresh_comment_nets", fail_refresh)
        await runner.handle_user_message(
            session.id,
            "Keep text",
            pins=[_pin(2, label=f"Key {rotated}")],
        )
        await _wait_idle(runner, session.id)
        after_comment_fail = [m for m in await runner.db.list_messages(session.id) if m.role == "user"][-1]
        assert after_comment_fail.content == "Keep text"
        assert after_comment_fail.pins == []

        # When fresh_values succeeds within the 0.5 s look throttle, pins use fresh_values too.
        fresh_secret = "sk_live_withinwindow654321"
        fresh = Values()
        fresh.learn(".env", f"FRESH_KEY={fresh_secret}\n")

        async def ok_refresh(sess: SessionSummary, *, skip_begin: bool = False) -> Values | None:
            return fresh

        monkeypatch.setattr(runner, "_refresh_comment_nets", ok_refresh)
        await runner.handle_user_message(
            session.id,
            "Fresh check",
            pins=[_pin(3, label=f"Fresh {fresh_secret}", image_data_url=f"data:image/jpeg;base64,/9j/{SECOND_SECRET}")],
        )
        await _wait_idle(runner, session.id)
        after_fresh = [m for m in await runner.db.list_messages(session.id) if m.role == "user"][-1]
        assert after_fresh.content == "Fresh check"
        assert after_fresh.pins[0].label == "Fresh (hidden: FRESH_KEY)"
        assert fresh_secret not in after_fresh.pins[0].model_dump_json()
        assert SECOND_SECRET not in (after_fresh.pins[0].image_data_url or "")

        # Same fresh_values path inside _drain_steers (add a new pending comment so refresh runs).
        await runner.db.add_line_comment(session.id, path="src/b.py", line=2, body="Note 2")
        rt = runner._rt(session.id)
        rt.active_run_id = "run-fresh-steer"
        steer = QueuedSteer(id="st-fresh", content="Update", mode="queue", created_at=utc_now())
        rt.steer_queue.append(steer)
        rt.steer_pins[steer.id] = [
            _pin(4, label=f"Steer {fresh_secret}", image_data_url=f"data:image/png;base64,iVBORw0KGgoA{SECOND_SECRET}")
        ]
        drained = await runner._drain_steers(session.id)
        assert drained[0].pins[0].label == "Steer (hidden: FRESH_KEY)"
        assert SECOND_SECRET not in (drained[0].pins[0].image_data_url or "")
        rt.active_run_id = None
    finally:
        await runner.shutdown()


async def test_fake_image_header_with_base64_secret_is_scrubbed_and_not_forwarded(
    tmp_path: Path,
) -> None:
    runner, project, listener, lm = await _make_runner(tmp_path)
    try:
        session = await runner.db.create_session(
            session_id="s1", title="Img", workspace_path=str(project), model_id="local-model"
        )
        runner.broadcaster.connect(session.id, listener)  # type: ignore[arg-type]

        fake_jpeg = f"data:image/jpeg;base64,/9j/{SECOND_SECRET}"
        fake_png = f"data:image/png;base64,iVBORw0KGgoA{SECOND_SECRET}"
        await runner.handle_user_message(
            session.id,
            "Inspect",
            pins=[
                _pin(1, image_data_url=fake_jpeg),
                _pin(2, image_data_url=fake_png),
                _pin(3, image_data_url=PNG_CROP),
            ],
        )
        await _wait_idle(runner, session.id)
        saved = (await runner.db.list_messages(session.id))[0]
        assert SECOND_SECRET not in (saved.pins[0].image_data_url or "")
        assert SECOND_SECRET not in (saved.pins[1].image_data_url or "")
        assert saved.pins[2].image_data_url == PNG_CROP
        assert pin_images(saved) == [PNG_CROP]

        sent = lm.seen_messages[0][1]["content"]
        assert [part["image_url"]["url"] for part in sent if part["type"] == "image_url"] == [PNG_CROP]

        # Direct Nets.events path scrubs header-prefixed secrets too.
        nets = Nets()
        await nets.begin("s1", str(project))
        out = list(
            nets.events(
                "s1",
                {
                    "type": "message_created",
                    "message": {
                        "role": "user",
                        "content": "Inspect",
                        "pins": [{"id": "p1", "image_data_url": fake_jpeg}],
                    },
                },
            )
        )[0]
        assert SECOND_SECRET not in json.dumps(out["message"]["pins"])
        assert "(hidden: AWS_ACCESS_KEY_ID)" in out["message"]["pins"][0]["image_data_url"]
    finally:
        await runner.shutdown()


# Regression guard for v6-1 Work.proof behavior in work.py (unchanged by 5b).
def test_work_emits_proof_when_checks_are_omitted() -> None:
    proof = ProofRecord(
        before_id="p_before",
        after_id="p_after",
        before_tree="dir:1",
        after_tree="dir:1",
        had_sign_in=True,
    )

    non_git_clean = work_of(
        _session(),
        WorkRecord(folder="/work/site", root="/work/site", facts=Facts(is_repo=False), proof=proof),
        Now(),
    )
    assert non_git_clean.checks is None
    assert non_git_clean.proof == ProofStatus(has_proof=True, proof_stale=False, had_sign_in=True)

    non_git_stale = work_of(
        _session(),
        WorkRecord(folder="/work/site", root="/work/site", facts=Facts(is_repo=False, files=2), proof=proof),
        Now(current_tree="dir:2"),
    )
    assert non_git_stale.checks is None
    assert non_git_stale.proof == ProofStatus(has_proof=True, proof_stale=True, had_sign_in=True)

    clean_git = work_of(
        _session(),
        WorkRecord(
            folder="/work/app",
            root="/work/app",
            facts=Facts(branch="main", target="main", files=0, tree="dir:2"),
            proof=proof,
        ),
        Now(),
    )
    assert clean_git.checks is None
    assert clean_git.proof == ProofStatus(has_proof=True, proof_stale=True, had_sign_in=True)

    new_session = work_of(_session(outcome=None), WorkRecord(proof=proof), Now())
    assert new_session.checks is None
    assert new_session.proof == ProofStatus(has_proof=True, proof_stale=False, had_sign_in=True)

    no_engine = work_of(_session(), WorkRecord(folder="/work/site", proof=proof), Now(has_engine=False))
    assert no_engine.checks is None
    assert no_engine.proof == ProofStatus(has_proof=True, proof_stale=False, had_sign_in=True)

    empty_proof = work_of(_session(), WorkRecord(folder="/work/site", proof=ProofRecord()), Now())
    assert empty_proof.checks is None
    assert empty_proof.proof is None
