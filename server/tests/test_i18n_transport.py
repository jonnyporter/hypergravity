"""Two readers, one helper and another language after a restart."""

import asyncio
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from hypergravity_server import i18n, words
from hypergravity_server.agent import SessionBroadcaster
from hypergravity_server.hyg import __main__ as hyg
from hypergravity_server.hyg import words as cli
from hypergravity_server.hyg.mac import HygProblem, Mac
from hypergravity_server.main import ReaderLanguage
from hypergravity_server.night_report import build_morning_report, load_morning_report
from hypergravity_server.notifications import PushRegistrationRequest
from hypergravity_server.work import Now, WorkRecord, work_of
from test_night_store import _init_git_repo, _make_store
from test_notifications import APNS_TOKEN, _make_harness, _until
from test_work import facts, record, session


@pytest.fixture
def languages(monkeypatch: pytest.MonkeyPatch) -> None:
    english = i18n.catalog("en")

    def catalog(tag: str) -> dict[str, Any]:
        if tag == "en":
            return english
        return {key: f"[{tag} {text}]" if isinstance(text, str)
                else {k: f"[{tag} {text['other']}]" for k in i18n.CATEGORIES}
                for key, text in english.items()}

    monkeypatch.setattr(i18n, "catalog", catalog)


async def test_two_readers_and_cli_json(languages: None, monkeypatch: pytest.MonkeyPatch) -> None:
    app = FastAPI()
    app.add_middleware(ReaderLanguage)

    @app.get("/")
    async def peek() -> str:
        await asyncio.sleep(0)
        return words.ANSWERED

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        async def read(tag: str) -> str:
            return (await client.get("/", headers={"Accept-Language": tag})).json()

        assert await asyncio.gather(read("de-AT"), read("ja"), read("en")) == [
            "[de Answered]", "[ja Answered]", "Answered"
        ]
        monkeypatch.setenv("LANG", "pl_PL.UTF-8")
        monkeypatch.delenv("LC_ALL", raising=False)
        monkeypatch.delenv("HYPERGRAVITY_LANG", raising=False)
        seen = []

        def run(argv: list[str]) -> int:
            seen.append((Mac("http://test", "", client=client), cli.DOC_USAGE))
            return 0

        monkeypatch.setattr(hyg, "_main", run)
        hyg.main(["ls"])
        monkeypatch.setenv("HYPERGRAVITY_LANG", "ja")
        hyg.main(["ls"])
        hyg.main(["ls", "--json"])
        assert [await mac.get("/") for mac, _ in seen] == ["[pl Answered]", "[ja Answered]", "Answered"]
        assert seen[0][1].startswith("[pl ") and seen[-1][1] == cli.DOC_USAGE
        assert words.ANSWERED == "Answered"


async def test_socket_change_does_not_change_other_readers(languages: None) -> None:
    hub = SessionBroadcaster()
    mac, phone, other = AsyncMock(), AsyncMock(), AsyncMock()
    renders = []
    events = []

    def render() -> dict[str, str]:
        renders.append(i18n.CURRENT_LOCALE.get())
        return {"line": words.ANSWERED}

    hub.on_event = lambda sid, event: events.append(event)
    hub.on_connect = lambda sid: [{"type": "work_updated", "work": {"line": words.ANSWERED}}]
    with i18n.locale("de"):
        hub.connect("s", mac)
        hub.connect("s", other)
    hub.connect("s", phone)
    try:
        hub.set_locale("s", phone, "ja")
        canonical = {"type": "work_updated", "work": {"line": "Answered"}}
        await hub.broadcast_work("s", canonical, render)
        hub.set_locale("s", mac, "pl")
        await hub.broadcast_work("s", canonical, render)
        async with asyncio.timeout(3):
            while any(ws.send_json.await_count < 3 for ws in (mac, phone, other)):
                await asyncio.sleep(0.01)
        assert sorted(renders) == ["de", "de", "ja", "ja", "pl"]
        assert events == [canonical, canonical]
        assert [call.args[0]["work"]["line"] for call in mac.send_json.await_args_list] == [
            "[de Answered]", "[de Answered]", "[pl Answered]"
        ]
        assert phone.send_json.call_args.args[0]["work"]["line"] == "[ja Answered]"
    finally:
        hub.close_all()


@pytest.mark.parametrize("code", [None, "source_file_missing"])
async def test_only_uncoded_fastapi_404_is_an_old_helper(code: str | None) -> None:
    def missing(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"detail": "Not Found", "code": code})

    async with httpx.AsyncClient(transport=httpx.MockTransport(missing), base_url="http://test") as client:
        with pytest.raises(HygProblem) as error:
            await Mac("http://test", "", client=client).get("/missing")
        assert error.value.code == (code or "old_helper")


async def test_an_import_failure_has_a_code() -> None:
    def missing(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"detail": "[file]", "code": "source_file_missing"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(missing), base_url="http://test") as client:
        with pytest.raises(HygProblem) as error:
            await Mac("http://test", "", client=client).post("/continue")
        assert error.value.code == "source_file_missing"
        assert str(error.value) == "[file]"
    assert cli.step_of({"status": "error", "timed_out": True, "output": "?"}).rest == ", timed out"
    assert cli.step_of({"status": "error", "timed_out": False, "output": "Command timed out"}).rest == ", failed"


def test_landing_reason_survives_json_and_redaction(languages: None) -> None:
    saved = record(facts=facts(takes_requests=True))
    with i18n.locale("de"):
        saved.failed_landing(words.part_excluded_reason(3, ["a"]), str)
    assert saved.left_out()
    old = WorkRecord.model_validate_json(saved.model_dump_json())
    en = work_of(session(), old, Now())
    with i18n.locale("pl"):
        shown = work_of(session(), old, Now())
        assert "[pl " in shown.line and "[de " not in shown.line
        assert en.event_id == shown.event_id
        assert "[pl " in i18n.label(str(words.IN_THE_MIDDLE.source))
    old.failed_landing(words.kept_moving("sensitive"), lambda text: text.replace("sensitive", "hidden"))
    assert "sensitive" not in old.model_dump_json()
    assert not old.left_out()


async def test_saved_title_and_morning_report(tmp_path: Path, languages: None) -> None:
    db, _, store = await _make_store(tmp_path)
    project = _init_git_repo(tmp_path / "repo")
    created = await db.create_session(title="New session", title_key="new_session", workspace_path=str(project), model_id="m")
    shift = await store.create_shift()
    sid = shift["id"]
    task = await store.add_task(project=str(project), prompt="Answered", shift_id=sid)
    await store.update_task(task["id"], state="ready")
    await store.update_shift(sid, stop_reason=words.night_disk_low(2.4, 5))
    report = await build_morning_report(store, sid)
    assert report.ready[0].proof == words.NIGHT_NO_CHANGES
    db, _, reopened = await _make_store(tmp_path)
    with i18n.locale("pl"):
        assert (await db.get_session(created.id)).display_title() == "[pl New session]"
        await db.update_session(created.id, title="New session")
        renamed = await db.get_session(created.id)
        assert renamed and not renamed.is_unnamed() and renamed.display_title() == "New session"
        saved = await load_morning_report(reopened, sid)
        assert saved.stop_reason.startswith("[pl ") and "2,4" in saved.stop_reason
        assert saved.ready[0].proof == words.NIGHT_NO_CHANGES
        assert saved.ready[0].title == "Answered"
    assert (await load_morning_report(reopened, sid)).ready == report.ready


async def test_push_uses_the_registered_device_language(
    tmp_path: Path, languages: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hypergravity_server.db import utc_now
    from hypergravity_server.models import UserQuestion

    _, db, agent, keeper, _, pushes, _, device = _make_harness(tmp_path, "http://test")
    await db.init()
    sent = AsyncMock(return_value=True)
    monkeypatch.setattr(pushes, "_send_box", sent)
    monkeypatch.setattr(pushes, "_ensure_push_ready", AsyncMock(return_value=True))
    await pushes.start()
    try:
        await pushes.register(device, PushRegistrationRequest(locale="ja-JP", apns_token=APNS_TOKEN))
        await pushes.register(device, PushRegistrationRequest(level="needs_you"))
        assert (await db.get_device_push(device))["locale"] == "ja"
        with i18n.locale("de"):
            assert await pushes.notify_night_report(shift_id="s", ready_count=2, needs_you_count=0, not_done_count=0)
        assert sent.call_args.args[1]["body"].startswith("[ja ")
        entry = await db.create_session(title="New session", title_key="new_session",
                                        workspace_path=str(tmp_path), model_id="m")
        await keeper.created(entry)
        question = UserQuestion(id="q1", session_id=entry.id, tool_call_id="t1",
                                question="Answered", created_at=utc_now())
        waiter = await agent.wait_for_answer(question, "run")
        try:
            await db.create_question(question)
            await agent.broadcaster.broadcast(entry.id, {"type": "question_required", "question": question.model_dump()})
            await _until(lambda: keeper.work_for(agent.with_status(entry)).why == "question")
            work = keeper.work_for(agent.with_status(entry))
            assert work.event_id
            with i18n.locale("pl"):
                await pushes._dispatch_event(entry.id, work.event_id, work.state, work.why)
            payload = sent.call_args.args[1]
            assert payload["title"] == "[ja New session]"
            assert payload["body"] == "Answered" and payload["asks_id"] == question.id
        finally:
            waiter.cancel()
    finally:
        await pushes.close()
        await keeper.close()


async def test_session_socket_replays_current_work_and_keeps_english_for_dedup(
    tmp_path: Path, languages: None,
) -> None:
    from hypergravity_server.main import create_app

    cfg, db, agent, keeper, _, pushes, _, _ = _make_harness(tmp_path, "http://test")
    await db.init()
    saved = await db.create_session(title="Example", workspace_path=str(tmp_path), model_id="m")
    app = create_app(config=cfg, db=db, enable_mdns=False, enable_wormhole=False)
    app.state.config = cfg
    app.state.agent, app.state.db = agent, db
    app.state.broadcaster = agent.broadcaster
    app.state.live_sockets = set()
    incoming: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    outgoing: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    scope = {
        "type": "websocket", "path": f"/ws/sessions/{saved.id}", "scheme": "ws", "query_string": b"",
        "client": ("127.0.0.1", 50000), "server": ("test", 80),
        "headers": [(b"authorization", f"Bearer {cfg.token}".encode()), (b"accept-language", b"de")],
    }

    async def read_line() -> str:
        frame = await asyncio.wait_for(outgoing.get(), 3)
        event = json.loads(frame["text"])
        assert event["type"] == "work_updated"
        return event["work"]["line"]

    async def change(tag: str) -> None:
        payload = json.dumps({"type": "set_locale", "locale": tag})
        await incoming.put({"type": "websocket.receive", "text": payload})

    socket = asyncio.create_task(app(scope, incoming.get, outgoing.put))
    try:
        await incoming.put({"type": "websocket.connect"})
        assert (await asyncio.wait_for(outgoing.get(), 3))["type"] == "websocket.accept"
        assert (await read_line()).startswith("[de ")
        await change("ja")
        assert (await read_line()).startswith("[ja ")
        with i18n.locale("pl"):
            keeper.tell(saved.id)
        assert (await read_line()).startswith("[ja ")
        assert keeper.live(saved.id).told.line == words.NOTHING_ASKED
        await change("pl")
        assert (await read_line()).startswith("[pl ")
        assert keeper.live(saved.id).told.line == words.NOTHING_ASKED
    finally:
        await incoming.put({"type": "websocket.disconnect", "code": 1000})
        await asyncio.wait_for(socket, 3)
        await pushes.close()
        await keeper.close()
    assert not agent.broadcaster.has_listeners(saved.id)


async def test_program_output_is_preserved_separately_from_the_explanation(
    tmp_path: Path, languages: None
) -> None:
    from hypergravity_server.work_details import failure

    db, _, _ = await _make_store(tmp_path)
    saved = await db.create_session(title="Test", workspace_path=str(tmp_path), model_id="m")
    await db.begin_run(saved.id, "2026-12-25T09:00:00Z")
    with i18n.locale("de"):
        await db.end_run(saved.id, "error", words.program_failed("Program stopped.", "Missing file"))
    run = (await db.get_session(saved.id)).last_run
    assert run.detail == "Program stopped. It said: Missing file."
    with i18n.locale("pl"):
        assert "Missing file" in failure(run)[0]
        assert "Program stopped" not in failure(run)[0]


async def test_journal_replays_only_generated_words(tmp_path: Path, languages: None) -> None:
    from test_rules_store import _make_store as make_rules

    _, store = await make_rules(tmp_path)
    run = await store.create_run(owner_id="r", trigger_kind="manual", summary=words.RULE_UNCERTAIN)
    rid = run["run_id"]
    await store.append_journal_event(
        run_id=rid, owner_kind="rule", owner_id="r", event_kind="notice",
        detail_json={"summary": words.RULE_UNCERTAIN, "title": "Answered"},
    )
    with i18n.locale("pl"):
        saved = await store.get_run(rid)
        assert saved and saved["summary"] == words.RULE_UNCERTAIN
        assert saved["summary"].startswith("[pl ") and "summary_json" not in saved
        event, = await store.list_journal_events(run_id=rid)
        assert "labels_json" not in event
        assert json.loads(event["detail_json"]) == {"summary": words.RULE_UNCERTAIN, "title": "Answered"}


async def test_night_journal_uses_reader_language(tmp_path: Path, languages: None) -> None:
    _, rules, store = await _make_store(tmp_path)
    project = _init_git_repo(tmp_path / "repo")
    task = await store.add_task(project=str(project), prompt="Answered")
    run = await store.start_task_run(task["id"], summary=words.NIGHT_NO_CHANGES)
    rid = run["run_id"]
    assert "summary_json" not in run
    await store.update_task_run(rid, task_id=task["id"], summary=words.night_disk_low(2.4, 5), event_kind="notice")
    with i18n.locale("pl"):
        saved = await rules.get_run(rid)
        assert saved and "2,4" in saved["summary"]
        event = (await store.list_journal_events(run_id=rid))[-1]
        assert json.loads(event["detail_json"])["summary"] == saved["summary"]


def test_cli_uses_codes_before_legacy_english(languages: None) -> None:
    old = str(words.NOT_OFFERED)
    with i18n.locale("pl"):
        assert HygProblem(old).matches("not_offered", words.NOT_OFFERED)
        assert HygProblem("anything", code="not_offered").matches("not_offered", words.NOT_OFFERED)
        assert not HygProblem(old, code="something_else").matches("not_offered", words.NOT_OFFERED)


async def test_computer_continue_is_a_fact(tmp_path: Path) -> None:
    from hypergravity_server.db import utc_now
    from hypergravity_server.hyg.computer import is_continue
    from hypergravity_server.models import UserQuestion

    db, _, _ = await _make_store(tmp_path)
    entry = await db.create_session(title="abc", workspace_path=str(tmp_path), model_id="m")
    await db.create_question(UserQuestion(
        id="q", session_id=entry.id, tool_call_id="t", question="Sign in", options=["Weiter"],
        allow_custom=False, purpose="computer_continue", created_at=utc_now(),
    ))
    question, = await db.list_pending_questions(entry.id)
    assert is_continue(question.model_dump())
    assert not is_continue({"purpose": "other", "allow_custom": False, "options": ["Go on"]})
    assert is_continue({"allow_custom": False, "options": ["Go on"]})
