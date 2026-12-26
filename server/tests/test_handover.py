"""Hand-over prompt building, clean reset, scrubbing, and failed-try capture."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from office import git, make_repo, own_surroundings  # noqa: F401

from hypergravity_server.agent import (
    MODE_INSTRUCTIONS,
    AgentRunner,
    ApprovalManager,
    QuestionManager,
    SessionBroadcaster,
)
from hypergravity_server.agents.process import SessionGone
from hypergravity_server.agents.run import catching_up, run_agent
from hypergravity_server.agents.turn import AgentTurn, Ending
from hypergravity_server.conversation import write_out
from hypergravity_server.db import Database, utc_now
from hypergravity_server.engine import Engine
from hypergravity_server.files import net as net_mod
from hypergravity_server.files.hiding import Values
from hypergravity_server.files.net import Nets
from hypergravity_server.lmstudio import LMStudioClient
from hypergravity_server.models import (
    Asked,
    CatalogSnapshot,
    ChatMessage,
    Instructions,
    PlanStep,
    SessionSummary,
    Work,
    WorkHandover,
)
from hypergravity_server.projects import Projects
from hypergravity_server.work import Agreed, FailedTry, WorkRecord
from hypergravity_server.work_keeper import WorkKeeper


def _session(folder: str = "/work", **more: Any) -> SessionSummary:
    return SessionSummary(
        id="s1",
        title="Work",
        workspace_path=folder,
        agent_id=more.pop("agent_id", "codex"),
        model_id="default",
        created_at=utc_now(),
        updated_at=utc_now(),
        **more,
    )


def _msg(msg_id: str, role: str, content: str = "", **more: Any) -> ChatMessage:
    return ChatMessage(
        id=msg_id,
        session_id="s1",
        role=role,  # type: ignore[arg-type]
        content=content,
        created_at=more.pop("created_at", utc_now()),
        **more,
    )


def test_asked_handover_and_work_handover_models() -> None:
    plain = Asked(do="fix_checks")
    assert plain.clean is False
    assert plain.model_dump() == {"do": "fix_checks", "branch": None}

    normal = Asked(do="hand_over")
    assert normal.clean is False
    assert normal.model_dump() == {"do": "hand_over", "branch": None}

    clean = Asked(do="hand_over", clean=True, auto=True)
    raw = clean.model_dump_json()
    assert Asked.model_validate_json(raw) == clean
    assert clean.model_dump() == {"do": "hand_over", "branch": None, "auto": True, "clean": True}

    handover = WorkHandover(
        from_agent="claude",
        to_agent="codex",
        step="step 4 of 6",
        kept_attempts=3,
        clean=False,
        auto=False,
        at="2026-12-25T23:12:00Z",
    )
    work = Work(state="working", why="writing", line="Handing over to Codex", handover=handover)
    assert Work.model_validate_json(work.model_dump_json()).handover == handover
    older = Work.model_validate_json('{"state": "done", "why": "answered", "line": "Answered"}')
    assert older.handover is None


async def test_db_said_and_add_message_scrub_handover_user_messages(tmp_path: Path) -> None:
    secret = "sk-handover-9988776655443322"
    db = Database(tmp_path / "test.db")
    await db.init()
    values = Values()
    values.learn(".env", f"API_KEY={secret}\n")
    db.without_values = lambda sid, thing, key="": (
        values.out_of(thing) if isinstance(thing, str) else _scrub_obj(values, thing)
    )

    session = await db.create_session(title="Handover", workspace_path=str(tmp_path), model_id="m")

    # Regular user messages and non-handover button prompts remain as written.
    regular = ChatMessage(
        id="u1",
        session_id=session.id,
        role="user",
        content=f"Use {secret}",
        created_at=utc_now(),
    )
    go_on = ChatMessage(
        id="u2",
        session_id=session.id,
        role="user",
        content=f"Continue with {secret}",
        asked=Asked(do="go_on"),
        created_at=utc_now(),
    )
    handover = ChatMessage(
        id="u3",
        session_id=session.id,
        role="user",
        content=f"Brief mentions {secret}",
        asked=Asked(do="hand_over", clean=True),
        created_at=utc_now(),
    )

    assert db._said(regular)[0] == f"Use {secret}"
    assert db._said(go_on)[0] == f"Continue with {secret}"
    assert secret not in db._said(handover)[0]
    assert "(hidden: API_KEY)" in db._said(handover)[0]

    saved_regular = await db.add_message(regular)
    saved_handover = await db.add_message(handover)
    assert saved_regular is not None and saved_regular.content == f"Use {secret}"
    assert saved_handover is not None and secret not in saved_handover.content

    listed = {m.id: m for m in await db.list_messages(session.id)}
    assert listed["u1"].content == f"Use {secret}"
    assert secret not in listed["u3"].content
    assert "(hidden: API_KEY)" in listed["u3"].content

    updated = handover.model_copy(update={"content": f"Updated brief {secret}"})
    await db.update_message(updated)
    relisted = {m.id: m for m in await db.list_messages(session.id)}
    assert secret not in relisted["u3"].content


def _scrub_obj(values: Values, obj: Any) -> Any:
    if isinstance(obj, str):
        return values.out_of(obj)
    if isinstance(obj, dict):
        return {k: _scrub_obj(values, v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_scrub_obj(values, item) for item in obj]
    return obj


async def test_nets_events_scrubs_handover_user_messages(tmp_path: Path) -> None:
    secret = "sk-event-secret-112233445566"
    repo = make_repo(tmp_path / "repo")
    (repo / ".gitignore").write_text(".env\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "Ignore env")
    (repo / ".env").write_text(f"SERVICE_KEY={secret}\n")

    nets = Nets()
    await nets.begin("s1", str(repo))

    regular_event = {
        "type": "message_created",
        "message": {"id": "m1", "role": "user", "content": f"Keep {secret}", "asked": None},
    }
    go_on_event = {
        "type": "message_created",
        "message": {
            "id": "m2",
            "role": "user",
            "content": f"Keep {secret}",
            "asked": {"do": "go_on"},
        },
    }
    handover_event = {
        "type": "message_created",
        "message": {
            "id": "m3",
            "role": "user",
            "content": f"Drop {secret}",
            "asked": {"do": "hand_over", "clean": False},
        },
    }

    assert list(nets.events("s1", regular_event))[0]["message"]["content"] == f"Keep {secret}"
    assert list(nets.events("s1", go_on_event))[0]["message"]["content"] == f"Keep {secret}"
    scrubbed = list(nets.events("s1", handover_event))[0]
    assert secret not in scrubbed["message"]["content"]
    assert "(hidden: SERVICE_KEY)" in scrubbed["message"]["content"]

    # Shared global values also scrub hand-over user messages before session begin.
    shared = Values()
    shared.learn(".env", f"GLOBAL_KEY={secret}\n")
    shared_nets = Nets(shared=shared)
    shared_scrubbed = list(shared_nets.events("s2", handover_event))[0]
    assert secret not in shared_scrubbed["message"]["content"]
    assert list(shared_nets.events("s2", regular_event))[0]["message"]["content"] == f"Keep {secret}"


async def test_nets_begin_stays_unknown_until_scan_completes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "sk-nested-env-445566778899"
    repo = make_repo(tmp_path / "repo")
    (repo / ".gitignore").write_text("**/local.env\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "Ignore nested env")
    sub = repo / "sub"
    sub.mkdir()
    (sub / "local.env").write_text(f"NESTED_KEY={secret}\n")

    entered = asyncio.Event()
    release = asyncio.Event()
    real_files_with_keys = net_mod.files_with_keys

    async def gated_files(root: str) -> Any:
        entered.set()
        await release.wait()
        return await real_files_with_keys(root)

    monkeypatch.setattr(net_mod, "files_with_keys", gated_files)
    nets = Nets()
    first = asyncio.create_task(nets.begin("s1", str(repo)))
    await entered.wait()
    assert nets.knows("s1") is False

    second = asyncio.create_task(nets.begin("s1", str(repo)))
    await asyncio.sleep(0)
    assert not second.done()
    assert nets.knows("s1") is False

    release.set()
    await asyncio.gather(first, second)
    assert nets.knows("s1") is True
    assert secret not in nets.out_of("s1", f"saw {secret}")

    # Forgetting while begin is in flight prevents resurrecting the session net.
    entered.clear()
    release.clear()
    in_flight = asyncio.create_task(nets.begin("s2", str(repo)))
    await entered.wait()
    nets.forget("s2")
    release.set()
    await in_flight
    assert nets.knows("s2") is False

    # A failing scan leaves knows() false so the next call retries.
    async def broken_ask(*args: Any, **kwargs: Any) -> str | None:
        raise OSError("git missing")

    monkeypatch.setattr(net_mod, "ask", broken_ask)
    with pytest.raises(OSError):
        await nets.begin("s3", str(repo))
    assert nets.knows("s3") is False


def test_conversation_write_out_cuts_at_latest_clean_handover() -> None:
    agreed = Agreed(goal="Fix retry backoff", decisions=["Keep API"], checks=["pytest"], revision=2)
    old_instructions = Instructions(files=["AGENTS.md"], text="Always run pytest.")
    old_catalog = CatalogSnapshot(sha256="abc", tool_count=1, skill_count=0, text="Tools:\n- s/t")

    history = [
        _msg("u1", "user", "First attempt", instructions=old_instructions, catalog=old_catalog),
        _msg("a1", "assistant", "Old wrong approach"),
        _msg("u2", "user", "Non-clean switch", asked=Asked(do="hand_over", clean=False)),
        _msg("a2", "assistant", "Still carrying old work"),
        _msg("u3", "user", "Clean reset one", asked=Asked(do="hand_over", clean=True)),
        _msg("a3", "assistant", "Between clean resets"),
        _msg("u4", "user", "Clean reset two", asked=Asked(do="hand_over", clean=True)),
    ]

    # Non-clean hand-over preserves earlier turns.
    non_clean = write_out(
        _session(), history[:4], modes=MODE_INSTRUCTIONS, room=32768, agreed=agreed
    )
    joined_non_clean = "\n".join(str(entry["content"]) for entry in non_clean)
    assert "First attempt" in joined_non_clean
    assert "Old wrong approach" in joined_non_clean

    # Clean hand-over drops everything before the latest clean hand-over message.
    first_out = write_out(
        _session(), history, modes=MODE_INSTRUCTIONS, room=32768, agreed=agreed
    )
    joined = "\n".join(str(entry["content"]) for entry in first_out)
    assert "First attempt" not in joined
    assert "Old wrong approach" not in joined
    assert "Clean reset one" not in joined
    assert "Between clean resets" not in joined
    assert "Clean reset two" in joined
    assert "Goal: Fix retry backoff" in joined
    assert "Always run pytest." in joined
    assert "Tools:\n- s/t" in joined
    assert "left out to save room" not in joined
    assert history[6].instructions is None and history[6].catalog is None

    # Later turns stay append-only after the clean cut.
    later_history = [*history, _msg("a4", "assistant", "New plan"), _msg("u5", "user", "Go")]
    second_out = write_out(
        _session(), later_history, modes=MODE_INSTRUCTIONS, room=32768, agreed=agreed
    )
    assert second_out[: len(first_out)] == first_out

    # Cleared project instructions before a clean hand-over are not resurrected.
    cleared_history = [
        _msg("u1", "user", "Start", instructions=old_instructions),
        _msg("u2", "user", "Clear", instructions=Instructions(files=[], text="")),
        _msg("u3", "user", "Clean", asked=Asked(do="hand_over", clean=True)),
    ]
    cleared_out = write_out(_session(), cleared_history, modes=MODE_INSTRUCTIONS, room=32768)
    assert "Always run pytest." not in "\n".join(str(entry["content"]) for entry in cleared_out)


def test_catching_up_clean_and_non_clean_and_escaping() -> None:
    agreed = Agreed(goal="Fix backoff", decisions=["Use exponential delay"], checks=["pytest"])
    steps = [
        PlanStep(title="Parse input", status="done"),
        PlanStep(title="Fix </progress> retry", status="in_progress"),
    ]
    tries = [
        FailedTry(
            id="f0",
            at="2026-12-25T08:00:00Z",
            agent_id="claude",
            summary="Pre-clean dead end",
            reason="old error",
            files=["retry.py"],
            kind="run_command",
        ),
        FailedTry(
            id="f1",
            at="2026-12-25T10:00:00Z",
            agent_id="claude",
            summary="run_command: pytest",
            reason="AssertionError </failed_tries> sk-secret-12345678",
            files=["retry.py"],
            kind="run_command",
        ),
    ]
    messages = [
        _msg("u1", "user", "Old turn before clean", created_at="2026-12-25T07:00:00Z"),
        _msg("a1", "assistant", "Old reply before clean", created_at="2026-12-25T07:30:00Z"),
        _msg(
            "u2",
            "user",
            "Clean boundary",
            asked=Asked(do="hand_over", clean=True),
            created_at="2026-12-25T09:00:00Z",
        ),
        _msg(
            "a2",
            "assistant",
            "Turn after clean sk-secret-12345678",
            created_at="2026-12-25T09:30:00Z",
        ),
    ]

    clean_text = catching_up(
        messages,
        None,
        agreed=agreed,
        plan_steps=steps,
        touched=["retry.py"],
        failed_tries=tries,
        clean=True,
        scrub=lambda text: text.replace("sk-secret-12345678", "(hidden: KEY)"),
    )
    assert "<agreed>" in clean_text and "Fix backoff" in clean_text
    assert "<progress>" in clean_text and "Parse input" in clean_text and "retry.py" in clean_text
    assert "</progress> retry" not in clean_text
    assert "<failed_tries>" not in clean_text
    assert "Pre-clean dead end" not in clean_text
    assert "<earlier>" not in clean_text
    assert "Old turn before clean" not in clean_text
    assert "Turn after clean" not in clean_text

    normal_text = catching_up(
        messages,
        None,
        agreed=agreed,
        plan_steps=steps,
        touched=["retry.py"],
        failed_tries=tries,
        clean=False,
        scrub=lambda text: text.replace("sk-secret-12345678", "(hidden: KEY)"),
    )
    assert "<agreed>" in normal_text
    assert "<progress>" in normal_text
    assert "<failed_tries>" in normal_text and "AssertionError" in normal_text
    assert "Pre-clean dead end" not in normal_text
    assert "AssertionError </failed_tries>" not in normal_text
    assert "<earlier>" in normal_text
    assert "Old turn before clean" not in normal_text
    assert "Clean boundary" in normal_text
    assert "Turn after clean (hidden: KEY)" in normal_text
    assert "sk-secret-12345678" not in normal_text


async def test_run_agent_clean_clears_and_bypasses_ref_including_session_gone(
    tmp_path: Path,
) -> None:
    repo = make_repo(tmp_path / "repo")
    db = Database(tmp_path / "test.db")
    await db.init()
    projects = Projects(db)
    await projects.start()
    runner = AgentRunner(
        db=db,
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        broadcaster=SessionBroadcaster(),
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    keeper = WorkKeeper(runner, Engine(), projects)
    try:
        session = await db.create_session(
            title="Switch",
            workspace_path=str(repo),
            agent_id="codex",
            model_id="default",
        )
        updated = await db.update_plan(
            session.id, [PlanStep(title="Fix retry", status="in_progress")]
        )
        assert updated is not None
        session = updated
        await keeper.created(session)
        record = keeper.record_of(session.id)
        assert record is not None
        record.agreed = Agreed(goal="Keep backoff stable", checks=["pytest"], revision=1)
        record.touched = ["retry.py"]
        record.failed_tries = [
            FailedTry(
                id="ft1",
                at="2026-12-25T09:00:00Z",
                agent_id="claude",
                summary="Old dead end",
                reason="failed",
                files=["retry.py"],
                kind="run_command",
            )
        ]
        await keeper.save(session.id)

        await db.add_message(
            ChatMessage(
                id="m1",
                session_id=session.id,
                role="user",
                content="Old pre-handover prompt",
                created_at="2026-12-25T08:00:00Z",
            )
        )
        await db.add_message(
            ChatMessage(
                id="m2",
                session_id=session.id,
                role="assistant",
                content="Old pre-handover reply",
                created_at="2026-12-25T08:30:00Z",
            )
        )
        await db.set_agent_ref(session.id, "claude", "claude-old", "m2")
        await db.set_agent_ref(session.id, "codex", "codex-old", "m2")

        await db.add_message(
            ChatMessage(
                id="m3",
                session_id=session.id,
                role="user",
                content="Start cleanly here",
                asked=Asked(do="hand_over", clean=True),
                created_at="2026-12-25T10:00:00Z",
            )
        )

        driver_refs: list[str | None] = []
        prompts: list[str] = []
        fail_once = True

        class _FakeDriver:
            def __init__(self, ref: str | None) -> None:
                self.ref = ref

            async def open(self) -> None:
                pass

            async def prompt(self, text: str, images: list[str]) -> Ending:
                nonlocal fail_once
                prompts.append(text)
                if fail_once:
                    fail_once = False
                    raise SessionGone
                self.ref = "codex-new"
                return Ending("completed")

            async def close(self) -> None:
                pass

        async def fake_driver(agent_id: str, turn: AgentTurn, ref: str | None) -> Any:
            driver_refs.append(ref)
            # Old refs for both agents are already cleared before opening the driver.
            assert await db.get_agent_ref(session.id, "codex") == (None, None)
            assert await db.get_agent_ref(session.id, "claude") == (None, None)
            return _FakeDriver(ref)

        runner.agents.driver = fake_driver  # type: ignore[method-assign]
        await db.begin_run(session.id, utc_now())
        await run_agent(runner, session, "run-1")

        assert driver_refs == [None, None]
        assert len(prompts) == 2
        for sent in prompts:
            assert "<agreed>" in sent and "Keep backoff stable" in sent
            assert "<progress>" in sent and "Fix retry" in sent
            assert "Start cleanly here" in sent
            assert "<failed_tries>" not in sent and "Old dead end" not in sent
            assert "<earlier>" not in sent and "Old pre-handover prompt" not in sent
        assert (await db.get_agent_ref(session.id, "codex"))[0] == "codex-new"

        # A later SessionGone still excludes messages and failed tries before the clean hand-over.
        record.failed_tries.append(
            FailedTry(
                id="ft2",
                at="2026-12-25T11:00:00Z",
                agent_id="codex",
                summary="Post-clean dead end",
                reason="failed later",
                files=["retry.py"],
                kind="run_command",
            )
        )
        await keeper.save(session.id)
        prompts.clear()
        driver_refs.clear()
        fail_once = True
        await db.add_message(
            ChatMessage(
                id="m4",
                session_id=session.id,
                role="user",
                content="Follow-up after clean",
                created_at="2026-12-25T11:30:00Z",
            )
        )
        await db.begin_run(session.id, utc_now())

        async def fake_driver_after(agent_id: str, turn: AgentTurn, ref: str | None) -> Any:
            driver_refs.append(ref)
            return _FakeDriver(ref)

        runner.agents.driver = fake_driver_after  # type: ignore[method-assign]
        await run_agent(runner, session, "run-2")
        assert driver_refs == ["codex-new", None]
        assert len(prompts) == 2
        assert "Old pre-handover prompt" not in prompts[1]
        assert "Old dead end" not in prompts[1]
        assert "Post-clean dead end" in prompts[1]
        assert "Start cleanly here" in prompts[1]
        assert "Follow-up after clean" in prompts[1]

        # Switching back to an agent whose stored ref predates the clean reset clears that ref.
        await db.set_agent_ref(session.id, "claude", "claude-stale", "m2")
        prompts.clear()
        driver_refs.clear()
        fail_once = False
        claude_session = await db.update_session(session.id, agent_id="claude")
        assert claude_session is not None
        await db.begin_run(session.id, utc_now())
        await run_agent(runner, claude_session, "run-3")
        assert driver_refs == [None]
        assert "Old pre-handover prompt" not in prompts[0]
        assert "Old dead end" not in prompts[0]
        assert "Post-clean dead end" in prompts[0]
    finally:
        await keeper.close()
        await runner.shutdown()


@pytest.mark.parametrize("delete_during", ["agreed", "context", "session_gone"])
async def test_run_agent_aborts_when_session_deleted_mid_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, delete_during: str
) -> None:
    secret = "abc:def:ghi:jkl:mno:pqr"
    repo = make_repo(tmp_path / "repo")
    (repo / ".gitignore").write_text(".env\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "Ignore env")
    (repo / ".env").write_text(f"INTERNAL_KEY={secret}\n")

    db = Database(tmp_path / "test.db")
    await db.init()
    projects = Projects(db)
    await projects.start()
    runner = AgentRunner(
        db=db,
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        broadcaster=SessionBroadcaster(),
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    keeper = WorkKeeper(runner, Engine(), projects)
    try:
        session = await db.create_session(
            title="Delete mid turn",
            workspace_path=str(repo),
            agent_id="codex",
            model_id="default",
        )
        await keeper.created(session)
        record = keeper.record_of(session.id)
        assert record is not None
        if delete_during == "agreed":
            record.agreed = Agreed(goal="Keep secret safe", revision=1)
        else:
            record.touched = ["retry.py"]
        await keeper.save(session.id)
        await db.add_message(
            ChatMessage(
                id="m1",
                session_id=session.id,
                role="user",
                content=f"Handover mentions {secret}",
                asked=Asked(do="hand_over", clean=True),
                created_at=utc_now(),
            )
        )

        orig_refresh = runner._refresh_comment_nets
        deleted_once = False

        async def deleting_refresh(target: SessionSummary, *, skip_begin: bool = False) -> Any:
            nonlocal deleted_once
            values = await orig_refresh(target, skip_begin=skip_begin)
            if delete_during in ("agreed", "context") and not deleted_once:
                deleted_once = True
                await db.delete_session(session.id)
            return values

        monkeypatch.setattr(runner, "_refresh_comment_nets", deleting_refresh)

        prompts: list[str] = []

        class _FakeDriver:
            ref: str | None = None

            async def open(self) -> None:
                pass

            async def prompt(self, text: str, images: list[str]) -> Ending:
                prompts.append(text)
                if delete_during == "session_gone":
                    await db.delete_session(session.id)
                    runner.nets.forget(session.id)
                    raise SessionGone
                return Ending("completed")

            async def close(self) -> None:
                pass

        async def fake_driver(agent_id: str, turn: AgentTurn, ref: str | None) -> Any:
            return _FakeDriver()

        runner.agents.driver = fake_driver  # type: ignore[method-assign]
        await db.begin_run(session.id, utc_now())
        await run_agent(runner, session, "run-1")

        if delete_during in ("agreed", "context"):
            assert prompts == []
        else:
            assert len(prompts) == 1
            assert secret not in prompts[0]
    finally:
        await keeper.close()
        await runner.shutdown()


async def test_run_agent_awaits_nets_begin_before_storing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "sk-run-before-store-55667788"
    repo = make_repo(tmp_path / "repo")
    (repo / ".gitignore").write_text(".env\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "Ignore env")
    (repo / ".env").write_text(f"TOKEN={secret}\n")

    db = Database(tmp_path / "test.db")
    await db.init()
    runner = AgentRunner(
        db=db,
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        broadcaster=SessionBroadcaster(),
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    try:
        session = await db.create_session(
            title="Ordering", workspace_path=str(repo), agent_id="codex", model_id="default"
        )
        await db.add_message(
            ChatMessage(
                id="m1", session_id=session.id, role="user", content="Run it", created_at=utc_now()
            )
        )

        order: list[str] = []
        orig_begin = runner.nets.begin
        orig_add = db.add_message
        orig_update = db.update_message

        async def traced_begin(session_id: str, *folders: str) -> None:
            order.append("begin_start")
            await asyncio.sleep(0.02)
            await orig_begin(session_id, *folders)
            order.append("begin_end")

        async def traced_add(msg: ChatMessage, **kwargs: Any) -> Any:
            order.append("add_message")
            return await orig_add(msg, **kwargs)

        async def traced_update(msg: ChatMessage) -> None:
            order.append("update_message")
            await orig_update(msg)

        monkeypatch.setattr(runner.nets, "begin", traced_begin)
        monkeypatch.setattr(db, "add_message", traced_add)
        monkeypatch.setattr(db, "update_message", traced_update)

        class _SpeakingDriver:
            ref: str | None = "codex-1"

            def __init__(self, turn: AgentTurn) -> None:
                self._turn = turn

            async def open(self) -> None:
                order.append("driver_open")

            async def prompt(self, text: str, images: list[str]) -> Ending:
                await self._turn.say(f"Leaked {secret}")
                return Ending("completed")

            async def close(self) -> None:
                pass

        async def fake_driver(agent_id: str, turn: AgentTurn, ref: str | None) -> Any:
            return _SpeakingDriver(turn)

        runner.agents.driver = fake_driver  # type: ignore[method-assign]
        await db.begin_run(session.id, utc_now())
        await run_agent(runner, session, "run-1")

        assert order.index("begin_end") < order.index("driver_open")
        assert order.index("begin_end") < order.index("add_message")
        assert order.index("begin_end") < order.index("update_message")
        stored = (await db.list_messages(session.id))[-1].content
        assert secret not in stored
        assert "(hidden: TOKEN)" in stored
    finally:
        await runner.shutdown()


async def test_turn_end_step_appends_failed_tool_calls_via_work_agreed(tmp_path: Path) -> None:
    secret = "abc:def:ghi:jkl:mno:pqr"
    spaced_secret = "alpha bravo charlie delta echo"
    repo = make_repo(tmp_path / "repo")
    (repo / ".gitignore").write_text(".env\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "Ignore env")
    (repo / ".env").write_text(f'INTERNAL_KEY={secret}\nINTERNAL_SPACED_KEY="{spaced_secret}"\n')

    db = Database(tmp_path / "test.db")
    await db.init()
    projects = Projects(db)
    await projects.start()
    runner = AgentRunner(
        db=db,
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        broadcaster=SessionBroadcaster(),
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    keeper = WorkKeeper(runner, Engine(), projects)
    try:
        session = await db.create_session(
            title="Failed tries", workspace_path=str(repo), agent_id="codex", model_id="default"
        )
        turn = AgentTurn(runner, session, "run-1")

        # Direct AgentTurn call initializes nets before storing the first message.
        await turn.step("c_ok", "read_file", {"path": "README.md"})
        assert runner.nets.knows(session.id) is True
        await turn.end_step("c_ok", output="ok", worked=True)

        await turn.step("c_refused", "write_file", {"path": "a.py"})
        await turn.refuse_step("c_refused", "Rejected by user.")

        assert keeper.record_of(session.id) is None

        await turn.step("c_cmd", "run_command", {"command": f"pytest {secret}"})
        await turn.end_step("c_cmd", output=f"AssertionError with {secret}", worked=False)

        await turn.step("c_edit", "edit_file", {"path": "retry.py", "others": ["backoff.py"]})
        await turn.end_step("c_edit", output="File changed on disk", worked=False)

        await turn.step("c_cut", "run_command", {"command": "x" * 176 + secret})
        await turn.end_step("c_cut", output="x" * 289 + secret, worked=False)

        await turn.step("c_spaced", "run_command", {"command": "x" * 171 + f" {spaced_secret}"})
        await turn.end_step("c_spaced", output="x" * 284 + f" {spaced_secret}", worked=False)

        raw = (await db.load_work())[session.id]
        for leaked in (secret, "abc:def:gh", spaced_secret, "alpha bravo"):
            assert leaked not in raw
        record = WorkRecord.model_validate_json(raw)
        assert len(record.failed_tries) == 4

        first, second, third, fourth = record.failed_tries
        assert first.agent_id == "codex"
        assert first.kind == "run_command"
        assert first.summary.startswith("run_command:")
        assert "(hidden: INTERNAL_KEY)" in first.summary
        assert "(hidden: INTERNAL_KEY)" in first.reason
        assert "AssertionError" in first.reason

        assert second.kind == "edit_file"
        assert second.summary == "edit_file: retry.py"
        assert second.files == ["retry.py", "backoff.py"]
        assert "File changed on disk" in second.reason

        for leaked in (secret, "abc:def:gh"):
            assert leaked not in third.summary and leaked not in third.reason
        for leaked in (spaced_secret, "alpha bravo"):
            assert leaked not in fourth.summary and leaked not in fourth.reason
    finally:
        await keeper.close()
        await runner.shutdown()


async def test_turn_step_ensures_nets_before_hearing_first_env_write(tmp_path: Path) -> None:
    secret = "abc:def:ghi:jkl:mno:pqr"
    repo = make_repo(tmp_path / "repo")
    db = Database(tmp_path / "test.db")
    await db.init()
    broadcaster = SessionBroadcaster()
    runner = AgentRunner(
        db=db,
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        broadcaster=broadcaster,
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    events: list[dict[str, Any]] = []

    class _Listener:
        async def send_json(self, payload: dict[str, Any]) -> None:
            events.append(payload)

    try:
        session = await db.create_session(
            title="First env write", workspace_path=str(repo), agent_id="codex", model_id="default"
        )
        broadcaster.connect(session.id, _Listener())  # type: ignore[arg-type]
        assert runner.nets.knows(session.id) is False

        turn = AgentTurn(runner, session, "run-1")
        await turn.step("c1", "write_file", {"path": ".env", "content": f"INTERNAL_KEY={secret}\n"})
        await asyncio.sleep(0)

        assert runner.nets.knows(session.id) is True
        stored = (await db.list_messages(session.id))[-1].tool_calls[0].arguments_json
        started = next(event for event in events if event["type"] == "tool_call_started")
        sent = started["tool_call"]["arguments_json"]
        assert secret not in stored and "(hidden: INTERNAL_KEY)" in stored
        assert secret not in sent and "(hidden: INTERNAL_KEY)" in sent
    finally:
        await runner.shutdown()
