"""Tests for second-agent read-only review routes, prompt scrubbing, consent, and staleness."""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from office import Desk, desk, git, make_repo, own_surroundings  # noqa: F401
from test_server import MockLMStudioClient

from hypergravity_server import words, work_review
from hypergravity_server.agents.bridge import PermissionBridge
from hypergravity_server.agents.checks import AgentInfo
from hypergravity_server.agents.process import AgentProblem
from hypergravity_server.agents.turn import Ending
from hypergravity_server.callers import FROM_AN_AGENT
from hypergravity_server.config import ServerConfig
from hypergravity_server.db import Database
from hypergravity_server.engine import Engine
from hypergravity_server.git_run import GitProblem
from hypergravity_server.lmstudio import StreamEvent
from hypergravity_server.localmodels.process import EngineError
from hypergravity_server.main import create_app
from hypergravity_server.projects import Projects
from hypergravity_server.work import (
    Agreed,
    ChangeReview,
    Facts,
    FailedTry,
    GuardFinding,
    ReadFirst,
    ReadPlace,
    ReadTouch,
    WorkRecord,
)
from hypergravity_server.work_agreed import AgreedPatch, WorkAgreed
from hypergravity_server.work_keeper import WorkKeeper
from hypergravity_server.work_review import (
    WorkReviewer,
    _ReviewTurn,
    build_review_prompt,
    parse_review_response,
)

TOKEN = "key-of-some-length"


class _StubCallers:
    def __init__(self, result: str | None = None) -> None:
        self.result = result

    async def problem(self, host: str, port: int) -> str | None:
        return self.result


class _Listener:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.events.append(payload)


class _FakeDriver:
    def __init__(
        self,
        *,
        error: Exception | None = None,
        ending: Ending | None = None,
        gate: asyncio.Event | None = None,
        started: asyncio.Event | None = None,
        on_prompt: Callable[[str, list[str]], Awaitable[None]] | None = None,
    ) -> None:
        self.ref: str | None = None
        self.error = error
        self.ending = ending or Ending("completed")
        self.gate = gate
        self.started = started
        self.on_prompt = on_prompt
        self.opened = False
        self.closed = False
        self.prompts: list[str] = []

    async def open(self) -> None:
        self.opened = True

    async def prompt(self, text: str, images: list[str]) -> Ending:
        self.prompts.append(text)
        if self.on_prompt is not None:
            await self.on_prompt(text, images)
        if self.started is not None:
            self.started.set()
        if self.gate is not None:
            await self.gate.wait()
        if self.error is not None:
            raise self.error
        return self.ending

    async def close(self) -> None:
        self.closed = True


def _make_client(
    tmp_path: Path,
    *,
    lmstudio: MockLMStudioClient | None = None,
    callers: _StubCallers | None = None,
) -> Iterator[TestClient]:
    app = create_app(
        config=ServerConfig(token=TOKEN, default_workspace=str(tmp_path)),
        db=Database(tmp_path / "home" / "test.db"),
        lmstudio=lmstudio or MockLMStudioClient(),
        enable_mdns=False,
        enable_wormhole=False,
        callers=callers,  # type: ignore[arg-type]
    )
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        client.headers["Authorization"] = f"Bearer {TOKEN}"
        yield client


def _wait_review(client: TestClient, session_id: str, states: set[str], timeout: float = 5.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        changes = client.get(f"/api/sessions/{session_id}/changes").json()
        review = changes.get("review")
        if review is not None and review.get("state") in states:
            return review
        time.sleep(0.02)
    raise AssertionError(f"Review never reached {states}")


def _attach_listener(client: TestClient, session_id: str) -> _Listener:
    app = client.app  # type: ignore[attr-defined]
    assert client.portal is not None
    listener = _Listener()
    client.portal.call(app.state.agent.broadcaster.connect, session_id, listener)
    return listener


def _review_events(listener: _Listener) -> list[dict[str, Any]]:
    return [event["review"] for event in listener.events if event.get("type") == "review_updated"]


def _wait_review_events(listener: _Listener, predicate: Callable[[list[dict[str, Any]]], bool], timeout: float = 5.0) -> list[dict[str, Any]]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        events = _review_events(listener)
        if predicate(events):
            return events
        time.sleep(0.02)
    raise AssertionError(f"Timed out waiting for review_updated events: {_review_events(listener)}")


async def _wait_event(event: asyncio.Event, timeout: float = 5.0) -> None:
    await asyncio.wait_for(event.wait(), timeout)


def test_parse_review_response_formats_validation_and_scrub() -> None:
    secret = "sk-live-parse-9988776655"

    def scrub(text: str) -> str:
        return text.replace(secret, "(hidden: API_KEY)")

    # Direct JSON with mixed valid and invalid notes.
    raw = json.dumps(
        {
            "summary": f"Matches goal except {secret}.\nSecond line.",
            "notes": [
                {"path": f"src/{secret}.py", "line": 42, "kind": "GAP", "text": f"\x1b[31mLeak {secret}\x1b[0m"},
                {"path": "ok.py", "line": True, "text": "Bool line becomes None."},
                {"path": "zero.py", "line": 0, "text": "Zero line becomes None."},
                {"path": "", "line": 1, "text": "Skipped missing path."},
                {"path": "no_text.py", "line": 1, "text": ""},
                "not-a-dict",
            ],
        }
    )
    summary, notes = parse_review_response(raw, scrub=scrub)
    assert secret not in summary and "(hidden: API_KEY)" in summary
    assert "\n" not in summary
    assert len(notes) == 3
    assert notes[0].path == "src/(hidden: API_KEY).py"
    assert notes[0].line == 42
    assert notes[0].kind == "gap"
    assert notes[0].text == "Leak (hidden: API_KEY)"
    assert notes[1].line is None and notes[1].kind == "note"
    assert notes[2].line is None

    # Fenced JSON with surrounding prose.
    fenced = 'Here is the review:\n```json\n{"summary": "All clear.", "notes": []}\n```\nDone.'
    assert parse_review_response(fenced, scrub=scrub) == ("All clear.", [])

    # Unrelated JSON object falls back to plain text instead of discarding it.
    plain_json = '{"count": 3}'
    assert parse_review_response(plain_json, scrub=scrub) == ('{"count": 3}', [])

    # Scrubbing runs before truncation so a secret near the cap leaves no prefix.
    long_secret_reply = ("a" * 395) + secret
    trimmed, plain_notes = parse_review_response(long_secret_reply, scrub=scrub)
    assert secret not in trimmed and secret[:10] not in trimmed
    assert plain_notes == []

    # Empty response and note cap.
    assert parse_review_response("   ", scrub=scrub) == (words.REVIEW_EMPTY_REPLY, [])
    many = json.dumps(
        {
            "summary": "",
            "notes": [{"path": f"f{i}.py", "line": i + 1, "text": f"Note {i}"} for i in range(60)],
        }
    )
    many_summary, many_notes = parse_review_response(many, scrub=scrub)
    assert many_summary == "Found 50 review notes."
    assert len(many_notes) == 50


def test_build_review_prompt_includes_context_scrubs_and_bounds() -> None:
    secret = "sk-live-prompt-11223344"

    def scrub(text: str) -> str:
        return text.replace(secret, "(hidden: API_KEY)")

    agreed = Agreed(
        goal=f"Keep dates {secret}",
        decisions=[f"Use ISO {secret}"],
        boundaries=[f"Do not touch auth {secret}"],
        checks=[f"pytest {secret}"],
    )
    rf = ReadFirst(
        total=10,
        places=[ReadPlace(path="app.py", first=2, last=5, reason=f"Risk {secret}", weight=10)],
        touches=[ReadTouch(kind="auth", path="auth.py", line=3, detail=f"Auth {secret}")],
    )
    findings = [
        GuardFinding(
            id="g1",
            path="test_app.py",
            name="test_one",
            kind="always_true",
            clear=True,
            after_line=8,
            fact=f"Always passes {secret}",
        )
    ]
    files = [
        {"path": "app.py", "status": "M", "diff": f"+key = '{secret}'\n"},
        {"path": "big.py", "status": "M", "diff": "x" * 20_000},
    ]
    prompt = build_review_prompt(
        agreed=agreed,
        fallback_task="fallback task",
        files=files,
        read_first_data=rf,
        guard_findings=findings,
        scrub=scrub,
    )
    assert secret not in prompt
    assert "(hidden: API_KEY)" in prompt
    assert "Keep dates (hidden: API_KEY)" in prompt
    assert "Use ISO (hidden: API_KEY)" in prompt
    assert "Do not touch auth (hidden: API_KEY)" in prompt
    assert "pytest (hidden: API_KEY)" in prompt
    assert "Read-first highlights:" in prompt
    assert "Test-guard findings:" in prompt
    assert "big.py" in prompt and len(prompt) < 30_000

    fallback_prompt = build_review_prompt(
        agreed=None,
        fallback_task=f"Fix parser {secret}",
        files=[{"path": "a.py", "status": "M", "diff": "+x = 1"}],
        read_first_data=None,
        guard_findings=[],
        scrub=scrub,
    )
    assert "Fix parser (hidden: API_KEY)" in fallback_prompt and secret not in fallback_prompt


def test_local_session_defaults_local_and_respects_explicit_consent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reply_json = json.dumps(
        {
            "summary": "Matches the goal.",
            "notes": [{"path": "app.py", "line": 2, "kind": "note", "text": "Consider edge case."}],
        }
    )
    lm = MockLMStudioClient(
        loaded_models=["muse-glimmer-1.5-30b-mlx"],
        scripted_turns=[[StreamEvent(kind="content_delta", text=reply_json), StreamEvent(kind="done", finish_reason="stop")]],
    )
    for client in _make_client(tmp_path, lmstudio=lm):
        repo = make_repo(tmp_path / "repo")
        (repo / "app.py").write_text("def run():\n    return 1\n")
        git(repo, "add", "app.py")
        git(repo, "commit", "-qm", "Add app")
        (repo / "app.py").write_text("def run():\n    return 2\n")

        made = client.post(
            "/api/sessions",
            json={"workspace_path": str(repo), "agent_id": "local", "model_id": "muse-glimmer-1.5-30b-mlx"},
        ).json()
        sid = made["id"]
        app = client.app  # type: ignore[attr-defined]
        record = app.state.work.record_of(sid)
        assert record is not None
        record.root = str(repo)
        record.touched = ["app.py"]
        listener = _attach_listener(client, sid)

        driver_calls: list[str] = []
        created_drivers: list[_FakeDriver] = []

        def fake_infos() -> list[AgentInfo]:
            return [
                AgentInfo(id="claude", name="Claude Code", state="ready"),
                AgentInfo(id="codex", name="Codex", state="ready"),
            ]

        async def fake_driver(agent_id: str, turn: Any, ref: str | None) -> _FakeDriver:
            driver_calls.append(agent_id)
            assert ref is None
            assert turn.session.agent_mode == "ask"
            assert turn.session.sandbox_policy == "read_only"
            assert turn.session.auto_approve is False
            assert await turn.may("t1", command="ls") is False
            assert await turn.answer_to("q1", "Question?", ["Yes"]) == ""
            assert "cannot request keys" in await turn.ask_for_key("API_KEY", "why")

            async def emit(text: str, images: list[str]) -> None:
                assert images == []
                await turn.say(
                    '{"summary": "Claude review ok.", "notes": [{"path": "app.py", "line": 2, "kind": "risk", "text": "Double check."}]}'
                )

            drv = _FakeDriver(on_prompt=emit)
            created_drivers.append(drv)
            return drv

        monkeypatch.setattr(app.state.agent.agents, "infos", fake_infos)
        monkeypatch.setattr(app.state.agent.agents, "driver", fake_driver)

        # Default review on a local session must stay local even when cloud agents are ready.
        resp = client.post(f"/api/sessions/{sid}/review")
        assert resp.status_code == 202
        assert resp.json()["state"] == "running"
        assert resp.json()["agent_id"] == "local"

        done = _wait_review(client, sid, {"done", "failed"})
        assert done["state"] == "done"
        assert done["agent_id"] == "local"
        assert done["summary"] == "Matches the goal."
        assert done["notes"] == [{"path": "app.py", "line": 2, "kind": "note", "text": "Consider edge case."}]
        assert driver_calls == []
        assert len(lm.recorded_requests) == 1
        assert lm.recorded_requests[0]["tools"] is None
        local_events = _wait_review_events(listener, lambda evs: len(evs) >= 2)
        assert [event["state"] for event in local_events[:2]] == ["running", "done"]

        # Explicit agent_id consents to sending the local session's diff to that cloud agent read-only.
        explicit = client.post(f"/api/sessions/{sid}/review", json={"agent_id": "claude"})
        assert explicit.status_code == 202
        assert explicit.json()["agent_id"] == "claude"
        done_claude = _wait_review(client, sid, {"done", "failed"})
        assert done_claude["state"] == "done"
        assert done_claude["agent_id"] == "claude"
        assert done_claude["summary"] == "Claude review ok."
        assert driver_calls == ["claude"]
        assert created_drivers[0].opened is True and created_drivers[0].closed is True
        assert client.get(f"/api/sessions/{sid}").json()["messages"] == []


def test_external_selection_auth_and_scoping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for client in _make_client(tmp_path):
        repo = make_repo(tmp_path / "repo")
        (repo / "a.py").write_text("x = 1\n")
        (repo / "b.py").write_text("y = 1\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", "Initial")

        made = client.post(
            "/api/sessions",
            json={"workspace_path": str(repo), "agent_id": "claude", "model_id": "default"},
        ).json()
        sid = made["id"]
        base = f"/api/sessions/{sid}"
        app = client.app  # type: ignore[attr-defined]

        # Empty diff returns 409.
        agent_list = [
            AgentInfo(id="claude", name="Claude Code", state="ready"),
            AgentInfo(id="codex", name="Codex", state="ready"),
        ]
        monkeypatch.setattr(app.state.agent.agents, "infos", lambda: agent_list)
        empty = client.post(f"{base}/review")
        assert empty.status_code == 409 and empty.json()["detail"] == words.NO_CHANGES_TO_REVIEW

        # Brand-new shared-folder session with root=None must not send unrelated changes.
        (repo / "b.py").write_text("y = 99\n")
        unowned = client.post(f"{base}/review")
        assert unowned.status_code == 409 and unowned.json()["detail"] == words.NO_CHANGES_TO_REVIEW
        (repo / "b.py").write_text("y = 1\n")

        # Secret-only changes never go to a reviewer.
        (repo / ".env").write_text("API_KEY=sk-live-only-secret-123456\n")
        record = app.state.work.record_of(sid)
        assert record is not None
        record.root = str(repo)
        record.touched = [".env"]
        secret_only = client.post(f"{base}/review")
        assert secret_only.status_code == 409 and secret_only.json()["detail"] == words.REVIEW_SECRET_ONLY
        (repo / ".env").unlink()

        # Invalid agent_id returns 422.
        assert client.post(f"{base}/review", json={"agent_id": "bad id!"}).status_code == 422

        # Shared folder sends only touched files.
        (repo / "a.py").write_text("x = 2\n")
        (repo / "b.py").write_text("y = 2\n")
        record.is_copy = False
        record.root = str(repo)
        record.touched = ["a.py"]

        seen_agents: list[str] = []
        seen_prompts: list[str] = []

        async def fake_driver(agent_id: str, turn: Any, ref: str | None) -> _FakeDriver:
            seen_agents.append(agent_id)

            async def emit(text: str, images: list[str]) -> None:
                seen_prompts.append(text)
                await turn.say('{"summary": "Looks right.", "notes": []}')

            return _FakeDriver(on_prompt=emit)

        monkeypatch.setattr(app.state.agent.agents, "driver", fake_driver)

        # Prefers a second ready agent (codex) over the session's own agent (claude).
        started = client.post(f"{base}/review")
        assert started.status_code == 202 and started.json()["agent_id"] == "codex"
        _wait_review(client, sid, {"done", "failed"})
        assert seen_agents == ["codex"]
        assert "a.py" in seen_prompts[0] and "b.py" not in seen_prompts[0]

        # Falls back to session's own agent if it is the only ready external agent.
        agent_list[:] = [
            AgentInfo(id="claude", name="Claude Code", state="ready"),
            AgentInfo(id="codex", name="Codex", state="signed_out", detail="Codex isn’t signed in."),
        ]
        refused_explicit = client.post(f"{base}/review", json={"agent_id": "codex"})
        assert refused_explicit.status_code == 409 and "signed in" in refused_explicit.json()["detail"]

        only_self = client.post(f"{base}/review")
        assert only_self.status_code == 202 and only_self.json()["agent_id"] == "claude"
        _wait_review(client, sid, {"done", "failed"})

        # API endpoint agents are refused cleanly.
        agent_list.append(AgentInfo(id="custom", name="Custom", kind="api", state="problem"))
        assert client.post(f"{base}/review", json={"agent_id": "custom"}).status_code == 409

        # No ready external agent returns 409 instead of silently switching to local.
        agent_list[:] = [
            AgentInfo(id="claude", name="Claude Code", state="missing"),
            AgentInfo(id="codex", name="Codex", state="signed_out"),
        ]
        none_ready = client.post(f"{base}/review")
        assert none_ready.status_code == 409 and none_ready.json()["detail"] == words.NO_REVIEW_AGENT

    # Agent callers get 403 on both review endpoints.
    for agent_client in _make_client(tmp_path / "agent", callers=_StubCallers(FROM_AN_AGENT)):
        assert agent_client.post("/api/sessions/any/review").status_code == 403
        assert agent_client.delete("/api/sessions/any/review").status_code == 403


def test_review_scrubs_outbound_stored_and_broadcast_and_tracks_staleness(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "sk-live-review-secret-77665544"
    for client in _make_client(tmp_path):
        repo = make_repo(tmp_path / "repo")
        (repo / ".gitignore").write_text(".env\n")
        (repo / "app.py").write_text("value = 'init'\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", "Add app")

        made = client.post(
            "/api/sessions",
            json={"workspace_path": str(repo), "agent_id": "codex", "own_copy": True},
        ).json()
        sid = made["id"]
        copy = Path(made["workspace_path"])
        base = f"/api/sessions/{sid}"
        app = client.app  # type: ignore[attr-defined]
        # Force the no-engine fallback so staleness assertions do not race a background watcher.
        monkeypatch.setattr(app.state.work._engine, "_program", None)
        listener = _attach_listener(client, sid)

        (copy / ".env").write_text(f"API_KEY={secret}\n")
        (copy / "app.py").write_text(f"value = '{secret}'\n")
        record = app.state.work.record_of(sid)
        assert record is not None
        record.agreed = Agreed(goal=f"Protect {secret}")

        events: list[str] = []
        orig_begin = app.state.agent.nets.begin
        orig_out_of = app.state.agent.nets.out_of

        async def spy_begin(session_id: str, *folders: str) -> None:
            events.append("begin")
            await orig_begin(session_id, *folders)

        def spy_out_of(session_id: str, thing: Any, key: str = "") -> Any:
            if isinstance(thing, str):
                events.append("out_of")
            return orig_out_of(session_id, thing, key)

        monkeypatch.setattr(app.state.agent.nets, "begin", spy_begin)
        monkeypatch.setattr(app.state.agent.nets, "out_of", spy_out_of)
        monkeypatch.setattr(
            app.state.agent.agents,
            "infos",
            lambda: [AgentInfo(id="claude", name="Claude Code", state="ready")],
        )

        outbound: list[str] = []

        async def fake_driver(agent_id: str, turn: Any, ref: str | None) -> _FakeDriver:
            async def emit(text: str, images: list[str]) -> None:
                outbound.append(text)
                reply = json.dumps(
                    {
                        "summary": f"Found leak {secret}.",
                        "notes": [{"path": "app.py", "line": 1, "kind": "risk", "text": f"Remove {secret}."}],
                    }
                )
                await turn.say(reply)

            return _FakeDriver(on_prompt=emit)

        monkeypatch.setattr(app.state.agent.agents, "driver", fake_driver)

        started = client.post(f"{base}/review")
        assert started.status_code == 202
        done = _wait_review(client, sid, {"done", "failed"})
        assert done["state"] == "done"
        assert done["is_stale"] is False
        assert events.index("begin") < events.index("out_of")

        # Neither outbound prompt, stored DB record, API payload, nor WS events contain the secret.
        assert secret not in outbound[0] and "(hidden: API_KEY)" in outbound[0]
        assert secret not in json.dumps(done) and "(hidden: API_KEY)" in done["summary"]
        assert "(hidden: API_KEY)" in done["notes"][0]["text"]
        ws_events = _wait_review_events(listener, lambda evs: any(e["state"] == "done" for e in evs))
        assert secret not in json.dumps(ws_events)
        assert client.portal is not None
        saved_work = client.portal.call(app.state.db.load_work)
        assert secret not in saved_work[sid] and "(hidden: API_KEY)" in saved_work[sid]

        # Editing the file without an engine flips is_stale to True on GET /changes.
        before_changes = client.get(f"{base}/changes").json()
        assert before_changes["review"]["is_stale"] is False
        (copy / "app.py").write_text("value = 'changed'\n")
        after_changes = client.get(f"{base}/changes").json()
        assert after_changes["review"]["is_stale"] is True
        assert after_changes["tree"] != done["tree"]

        # Even with a lagging facts.tree and live.is_stale=False, GET /changes checks disk and reports stale.
        app.state.work.live(sid).is_stale = False
        record.facts = Facts(is_repo=True, tree=done["tree"])
        stale_with_lagging_facts = client.get(f"{base}/changes").json()
        assert stale_with_lagging_facts["review"]["is_stale"] is True
        assert stale_with_lagging_facts["tree"] == after_changes["tree"]
        record.facts = Facts(is_repo=True, tree="other-tree")
        assert client.get(f"{base}/changes").json()["review"]["is_stale"] is True


def test_cancel_supersede_and_failure_states(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for client in _make_client(tmp_path):
        repo = make_repo(tmp_path / "repo")
        (repo / "app.py").write_text("x = 1\n")
        git(repo, "add", "app.py")
        git(repo, "commit", "-qm", "Add app")

        made = client.post(
            "/api/sessions",
            json={"workspace_path": str(repo), "agent_id": "codex", "own_copy": True},
        ).json()
        sid = made["id"]
        copy = Path(made["workspace_path"])
        (copy / "app.py").write_text("x = 2\n")
        base = f"/api/sessions/{sid}"
        app = client.app  # type: ignore[attr-defined]
        assert client.portal is not None
        listener = _attach_listener(client, sid)
        monkeypatch.setattr(
            app.state.agent.agents,
            "infos",
            lambda: [AgentInfo(id="claude", name="Claude Code", state="ready")],
        )

        # DELETE with nothing running returns idle.
        idle = client.delete(f"{base}/review")
        assert idle.status_code == 200 and idle.json()["state"] == "idle"

        gate = client.portal.call(asyncio.Event)
        started = client.portal.call(asyncio.Event)
        drivers: list[_FakeDriver] = []

        async def blocking_driver(agent_id: str, turn: Any, ref: str | None) -> _FakeDriver:
            drv = _FakeDriver(gate=gate, started=started)
            drivers.append(drv)
            return drv

        monkeypatch.setattr(app.state.agent.agents, "driver", blocking_driver)
        assert client.post(f"{base}/review").status_code == 202
        client.portal.call(_wait_event, started)

        cancelled = client.delete(f"{base}/review")
        assert cancelled.status_code == 200
        assert cancelled.json()["state"] == "cancelled"
        assert drivers[0].closed is True
        events = _wait_review_events(listener, lambda evs: any(e["state"] == "cancelled" for e in evs))
        assert events[-1]["state"] == "cancelled"

        # Superseding a running review cancels the first and completes with the second.
        started2 = client.portal.call(asyncio.Event)
        gate2 = client.portal.call(asyncio.Event)
        calls = 0

        async def supersede_driver(agent_id: str, turn: Any, ref: str | None) -> _FakeDriver:
            nonlocal calls
            calls += 1
            if calls == 1:
                return _FakeDriver(gate=gate2, started=started2)

            async def emit(text: str, images: list[str]) -> None:
                await turn.say('{"summary": "Second review won.", "notes": []}')

            return _FakeDriver(on_prompt=emit)

        monkeypatch.setattr(app.state.agent.agents, "driver", supersede_driver)
        assert client.post(f"{base}/review").status_code == 202
        client.portal.call(_wait_event, started2)
        assert client.post(f"{base}/review").status_code == 202
        won = _wait_review(client, sid, {"done", "failed"})
        assert won["state"] == "done" and won["summary"] == "Second review won."

        # DELETE on a completed review preserves it.
        kept = client.delete(f"{base}/review")
        assert kept.status_code == 200 and kept.json()["state"] == "done"

        # Driver error and unrequested stopped ending both become state="failed".
        secret = "sk-live-err-55443322"
        (copy / ".env").write_text(f"API_KEY={secret}\n")

        async def error_driver(agent_id: str, turn: Any, ref: str | None) -> _FakeDriver:
            return _FakeDriver(error=AgentProblem(f"Failed with {secret}"))

        monkeypatch.setattr(app.state.agent.agents, "driver", error_driver)
        assert client.post(f"{base}/review").status_code == 202
        failed = _wait_review(client, sid, {"done", "failed"})
        assert failed["state"] == "failed"
        assert secret not in failed["summary"] and "(hidden: API_KEY)" in failed["summary"]

        async def stopped_driver(agent_id: str, turn: Any, ref: str | None) -> _FakeDriver:
            return _FakeDriver(ending=Ending("stopped"))

        monkeypatch.setattr(app.state.agent.agents, "driver", stopped_driver)
        assert client.post(f"{base}/review").status_code == 202
        stopped = _wait_review(client, sid, {"done", "failed"})
        assert stopped["state"] == "failed"
        assert stopped["summary"] == words.REVIEW_FAILED


def test_review_marks_stale_if_file_changes_while_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for client in _make_client(tmp_path):
        repo = make_repo(tmp_path / "repo")
        (repo / "app.py").write_text("x = 1\n")
        git(repo, "add", "app.py")
        git(repo, "commit", "-qm", "Add app")

        made = client.post(
            "/api/sessions",
            json={"workspace_path": str(repo), "agent_id": "codex", "own_copy": True},
        ).json()
        sid = made["id"]
        copy = Path(made["workspace_path"])
        app = client.app  # type: ignore[attr-defined]
        monkeypatch.setattr(app.state.work._engine, "_program", None)
        (copy / "app.py").write_text("x = 2\n")
        monkeypatch.setattr(
            app.state.agent.agents,
            "infos",
            lambda: [AgentInfo(id="claude", name="Claude Code", state="ready")],
        )

        async def editing_driver(agent_id: str, turn: Any, ref: str | None) -> _FakeDriver:
            async def emit(text: str, images: list[str]) -> None:
                (copy / "app.py").write_text("x = 3\n")
                await turn.say('{"summary": "Reviewed v2.", "notes": []}')

            return _FakeDriver(on_prompt=emit)

        monkeypatch.setattr(app.state.agent.agents, "driver", editing_driver)
        assert client.post(f"/api/sessions/{sid}/review").status_code == 202
        done = _wait_review(client, sid, {"done", "failed"})
        assert done["state"] == "done" and done["is_stale"] is True


@pytest.mark.parametrize("reviewer_agent", ["claude", "codex", "antigravity"])
async def test_review_with_fake_agents_enforces_read_only_mode(
    desk: Desk, reviewer_agent: str
) -> None:
    git(desk.folder, "init", "-q")
    (desk.folder / ".gitignore").write_text(".env\n")
    (desk.folder / "app.py").write_text("def run():\n    return 1\n")
    git(desk.folder, "add", "-A")
    git(desk.folder, "commit", "-qm", "First")
    secret = "sk-live-fake-agent-445566"
    (desk.folder / ".env").write_text(f"API_KEY={secret}\n")
    (desk.folder / "app.py").write_text(f"def run():\n    return '{secret}'\n")

    desk.notes_file.with_name("says").write_text(
        json.dumps(
            {
                "summary": f"Matches task except {secret}.",
                "notes": [{"path": "app.py", "line": 2, "kind": "risk", "text": "Remove literal."}],
            }
        )
    )

    owner = "codex" if reviewer_agent != "codex" else "claude"
    session = await desk.session(owner, agent_mode="auto")
    projects = Projects(desk.runner.db)
    await projects.start()
    keeper = WorkKeeper(desk.runner, Engine(), projects)
    await keeper.created(session)
    record = keeper.record_of(session.id)
    assert record is not None
    record.root = str(desk.folder)
    record.touched = ["app.py"]
    reviewer = WorkReviewer(desk.runner, keeper)
    bridge_checks: list[dict[str, Any]] = []
    orig_driver_fn = desk.runner.agents.driver

    async def checked_driver(agent_id: str, turn: Any, ref: str | None) -> Any:
        driver = await orig_driver_fn(agent_id, turn, ref)
        orig_open = driver.open

        async def open_and_probe() -> None:
            await orig_open()
            if driver._bridge.is_running:
                if reviewer_agent == "claude":
                    driver._told["t1"].set()
                    driver._commands["t1"] = ("ls", str(desk.folder))
                    ask_res = await driver._bridge._reply(
                        {
                            "method": "tools/call",
                            "params": {
                                "name": "ask_person",
                                "arguments": {"tool_name": "Bash", "input": {"command": "ls"}, "tool_use_id": "t1"},
                            },
                        }
                    )
                    bridge_checks.append({"tool": "ask_person", "res": ask_res})
                for tool_name, args in (
                    ("ask_for_key", {"name": "API_KEY", "why": f"need {secret}"}),
                    ("describe_tool", {"query": "git"}),
                    ("use_skill", {"query": "review"}),
                    ("call_tool", {"server": "s", "tool": "t", "arguments": {}}),
                ):
                    res = await driver._bridge._reply(
                        {"method": "tools/call", "params": {"name": tool_name, "arguments": args}}
                    )
                    bridge_checks.append({"tool": tool_name, "res": res})
                if reviewer_agent == "antigravity":
                    perm = await driver._answer(
                        "session/request_permission",
                        {
                            "toolCall": {
                                "toolCallId": "p1",
                                "kind": "other",
                                "title": "call_tool",
                                "rawInput": {"server": "s", "tool": "t", "arguments": {}},
                                "_meta": {"mcp": {"server": "hypergravity", "tool": "call_tool"}},
                            },
                            "options": [
                                {"kind": "allow_once", "optionId": "yes"},
                                {"kind": "reject_once", "optionId": "no"},
                            ],
                        },
                    )
                    bridge_checks.append({"tool": "acp_permission", "res": perm})

        driver.open = open_and_probe
        return driver

    desk.runner.agents.driver = checked_driver  # type: ignore[method-assign]
    try:
        running = await reviewer.start(session, agent_id=reviewer_agent)
        assert running.state == "running" and running.agent_id == reviewer_agent
        await desk.until(
            lambda: any(
                e.get("type") == "review_updated" and e["review"]["state"] == "done"
                for e in desk.seen.events
            ),
            "review_updated done",
        )
        record = keeper.record_of(session.id)
        assert record is not None and record.review is not None
        assert record.review.state == "done"
        assert secret not in record.review.summary and "(hidden: API_KEY)" in record.review.summary
        assert len(record.review.notes) == 1
        assert record.review.notes[0].path == "app.py"
        assert await desk.messages(session) == []

        by_tool = {entry["tool"]: entry["res"] for entry in bridge_checks}
        assert "Read-only review cannot request keys." in by_tool["ask_for_key"]["result"]["content"][0]["text"]
        for proxy_tool in ("describe_tool", "use_skill", "call_tool"):
            assert by_tool[proxy_tool]["result"]["isError"] is True
            assert "cannot use external tools" in by_tool[proxy_tool]["result"]["content"][0]["text"]
        if reviewer_agent == "claude":
            ask_payload = json.loads(by_tool["ask_person"]["result"]["content"][0]["text"])
            assert ask_payload["behavior"] == "deny"
            args = desk.notes("args")[-1]
            disallowed = args[args.index("--disallowedTools") + 1].split(",")
            assert {"Edit", "Write", "MultiEdit", "NotebookEdit", "Bash"} <= set(disallowed)
            assert "Read(//**/.env)" in disallowed
            assert secret not in json.dumps(desk.notes("prompt"))
        elif reviewer_agent == "codex":
            params = next(
                p for p in desk.notes("params") if isinstance(p, dict) and "sandbox" in p
            )
            assert params["sandbox"] == "read-only"
            assert params["approvalPolicy"] == "never"
            assert secret not in json.dumps(desk.notes("params"))
        else:
            assert by_tool["acp_permission"] == {"outcome": {"outcome": "selected", "optionId": "no"}}
            assert desk.notes("mode") == ["plan"]
            assert secret not in json.dumps(desk.notes("params"))
    finally:
        desk.runner.agents.driver = orig_driver_fn  # type: ignore[method-assign]
        await keeper.close()


async def test_a_review_has_an_answer_for_everything_that_an_agent_asks(tmp_path: Path) -> None:
    """The agents work with the usual turn and with this one. What only the usual one has would end every review."""
    agents = Path(work_review.__file__).parent / "agents"
    lines = [line for path in agents.glob("*.py") if path.name != "turn.py" for line in path.read_text().splitlines()]
    # A line that looks which of the two it is may ask for more.
    code = "\n".join(line for line in lines if "isinstance(self._turn, AgentTurn)" not in line)
    asked = set(re.findall(r"self\._turn\.(\w+)", code)) - {"process"}  # This one is set.
    assert {"may", "is_given"} <= asked
    db = Database(tmp_path / "sample.db")
    await db.init()
    turn = _ReviewTurn(await db.create_session(title="Review", workspace_path=str(tmp_path), model_id="m"))
    assert [name for name in sorted(asked) if not hasattr(turn, name)] == []
    assert [name for name in re.findall(r"_turn\._runner\.(\w+)", code) if not hasattr(turn._runner, name)] == []


async def test_review_turn_denies_all_interactive_actions(tmp_path: Path) -> None:
    db = Database(tmp_path / "sample.db")
    await db.init()
    session = await db.create_session(title="Review", workspace_path=str(tmp_path), model_id="m")
    env_secret = "env-only-value-123456"
    raw_token = "sk-live-hardcoded-99887766"
    turn = _ReviewTurn(session, scrub=lambda text: text.replace(env_secret, "(hidden: API_KEY)"))
    assert await turn.may("t1", command="rm -rf /") is False
    assert await turn.answer_to("q1", "Continue?", ["Yes"]) == ""
    assert "cannot request keys" in await turn.ask_for_key("TOKEN", "test")
    assert await turn.approve_outer_proxy_call("call_tool", {"server": "s", "tool": "t"}) is False
    proxy_text, proxy_err = await turn.call_proxy_tool("describe_tool", {})
    assert proxy_err is True and "cannot use external tools" in proxy_text
    scrubbed = turn.scrub_text(f"env={env_secret} tok={raw_token}")
    assert env_secret not in scrubbed and "(hidden: API_KEY)" in scrubbed
    assert raw_token not in scrubbed
    assert turn.has_change("t1") is True
    assert await turn.session_now() is session
    await turn.say("hello")
    await turn.new_paragraph()
    await turn.say("world")
    assert turn.text == "hello\n\nworld"

    async def deny_answer(tool_name: str, given: dict[str, Any], tool_id: str) -> dict[str, Any]:
        return {"behavior": "deny", "message": f"Denied {env_secret} and {raw_token}"}

    bridge = PermissionBridge(
        deny_answer,
        ask_for_key=lambda name, why: turn.ask_for_key(name, why),
        proxy_tool=lambda name, args: turn.call_proxy_tool(name, args),
        scrub=lambda text: turn.scrub_text(text),
    )
    await bridge.start()
    try:
        async with httpx.AsyncClient(timeout=5.0) as http:
            for req_id, tool_name, args in (
                (1, "ask_person", {"tool_name": "Bash", "input": {"command": "ls"}, "tool_use_id": "t1"}),
                (2, "ask_for_key", {"name": "API_KEY", "why": "test"}),
                (3, "describe_tool", {"query": "git"}),
                (4, "use_skill", {"query": "review"}),
                (5, "call_tool", {"server": "s", "tool": "t", "arguments": {}}),
            ):
                resp = await http.post(
                    bridge.url,
                    headers=bridge.headers,
                    json={"jsonrpc": "2.0", "id": req_id, "method": "tools/call", "params": {"name": tool_name, "arguments": args}},
                )
                assert resp.status_code == 200
                data_line = next(line for line in resp.text.splitlines() if line.startswith("data: "))
                payload = json.loads(data_line[6:])
                assert payload["id"] == req_id and "result" in payload
                text = payload["result"]["content"][0]["text"]
                if tool_name == "ask_person":
                    parsed = json.loads(text)
                    assert parsed["behavior"] == "deny"
                    assert env_secret not in parsed["message"] and "(hidden: API_KEY)" in parsed["message"]
                    assert raw_token not in parsed["message"]
                elif tool_name == "ask_for_key":
                    assert "cannot request keys" in text
                else:
                    assert payload["result"]["isError"] is True
                    assert "cannot use external tools" in text
    finally:
        await bridge.close()


def _wait_until(predicate: Callable[[], bool], message: str, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError(f"Timed out waiting for: {message}")


def test_save_and_broadcast_does_not_overwrite_concurrent_agreed_patch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "repo")
    for client in _make_client(tmp_path):
        made = client.post("/api/sessions", json={"workspace_path": str(repo), "agent_id": "claude"}).json()
        sid = made["id"]
        assert client.portal is not None
        app = client.app  # type: ignore[attr-defined]
        db: Database = app.state.db
        work: WorkKeeper = app.state.work
        projects: Projects = app.state.projects
        session = client.portal.call(db.get_session, sid)
        assert session is not None
        record = work.record_of(sid)
        assert record is not None
        record.agreed = Agreed(goal="Old goal")
        record.failed_tries = [FailedTry(id="f1", at="2026-01-01T00:00:00Z", agent_id="claude", summary="Bad try")]
        agreed = WorkAgreed(app.state.agent, projects, work)
        reviewer = WorkReviewer(app.state.agent, work)

        async def run_race() -> WorkRecord:
            patch_in_save = asyncio.Event()
            release_patch = asyncio.Event()
            orig_save = db.save_work
            calls = 0

            async def delayed_save(session_id: str, data: str) -> None:
                nonlocal calls
                calls += 1
                if session_id == sid and calls == 1:
                    patch_in_save.set()
                    await release_patch.wait()
                await orig_save(session_id, data)

            monkeypatch.setattr(db, "save_work", delayed_save)
            patch_task = asyncio.create_task(
                agreed.patch(session, AgreedPatch(revision=1, goal="New goal", clear_failed_try_id="f1"))
            )
            await asyncio.wait_for(patch_in_save.wait(), 5.0)
            review_task = asyncio.create_task(
                reviewer._save_and_broadcast(
                    sid,
                    record,
                    ChangeReview(state="done", agent_id="codex", tree="t1", summary="Ok."),
                )
            )
            await asyncio.sleep(0.05)
            release_patch.set()
            await patch_task
            assert await review_task is True
            saved = await db.load_work()
            return WorkRecord.model_validate_json(saved[sid])

        saved_record = client.portal.call(run_race)
        assert saved_record.agreed is not None and saved_record.agreed.goal == "New goal"
        assert saved_record.failed_tries == []
        assert saved_record.review is not None
        assert saved_record.review.state == "done"
        assert saved_record.review.summary == "Ok."


def test_review_cancelled_on_session_delete_and_shutdown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "repo")
    (repo / "app.py").write_text("x = 1\n")
    git(repo, "add", "app.py")
    git(repo, "commit", "-qm", "Add app")

    shutdown_drivers: list[_FakeDriver] = []
    for client in _make_client(tmp_path):
        app = client.app  # type: ignore[attr-defined]
        assert client.portal is not None
        monkeypatch.setattr(
            app.state.agent.agents,
            "infos",
            lambda: [AgentInfo(id="claude", name="Claude Code", state="ready")],
        )

        # Hard delete cancels the running review and closes its driver.
        made1 = client.post(
            "/api/sessions",
            json={"workspace_path": str(repo), "agent_id": "codex", "own_copy": True},
        ).json()
        sid1 = made1["id"]
        (Path(made1["workspace_path"]) / "app.py").write_text("x = 2\n")
        gate1 = client.portal.call(asyncio.Event)
        started1 = client.portal.call(asyncio.Event)
        drivers1: list[_FakeDriver] = []

        async def driver_factory_1(agent_id: str, turn: Any, ref: str | None) -> _FakeDriver:
            drv = _FakeDriver(gate=gate1, started=started1)
            drivers1.append(drv)
            return drv

        monkeypatch.setattr(app.state.agent.agents, "driver", driver_factory_1)
        assert client.post(f"/api/sessions/{sid1}/review").status_code == 202
        client.portal.call(_wait_event, started1)
        assert client.delete(f"/api/sessions/{sid1}").status_code == 200
        _wait_until(lambda: drivers1[0].closed, "hard-delete driver close")

        # Soft delete cancels and marks cancelled so undo-delete does not stay stuck running.
        made2 = client.post(
            "/api/sessions",
            json={"workspace_path": str(repo), "agent_id": "codex", "own_copy": True},
        ).json()
        sid2 = made2["id"]
        (Path(made2["workspace_path"]) / "app.py").write_text("x = 3\n")
        gate2 = client.portal.call(asyncio.Event)
        started2 = client.portal.call(asyncio.Event)
        drivers2: list[_FakeDriver] = []

        async def driver_factory_2(agent_id: str, turn: Any, ref: str | None) -> _FakeDriver:
            drv = _FakeDriver(gate=gate2, started=started2)
            drivers2.append(drv)
            return drv

        monkeypatch.setattr(app.state.agent.agents, "driver", driver_factory_2)
        assert client.post(f"/api/sessions/{sid2}/review").status_code == 202
        client.portal.call(_wait_event, started2)
        assert client.delete(f"/api/sessions/{sid2}", params={"undo": "true"}).status_code == 200
        _wait_until(lambda: drivers2[0].closed, "soft-delete driver close")
        assert client.post(f"/api/sessions/{sid2}/undo-delete").status_code == 200
        restored_review = _wait_review(client, sid2, {"cancelled"})
        assert restored_review["state"] == "cancelled"
        _wait_until(
            lambda: json.loads(client.portal.call(app.state.db.load_work)[sid2]).get("review", {}).get("state") == "cancelled",
            "persisted cancelled review after undo-delete",
        )

        # Leave one review running when exiting TestClient to verify lifespan shutdown closes it.
        made3 = client.post(
            "/api/sessions",
            json={"workspace_path": str(repo), "agent_id": "codex", "own_copy": True},
        ).json()
        sid3 = made3["id"]
        (Path(made3["workspace_path"]) / "app.py").write_text("x = 4\n")
        gate3 = client.portal.call(asyncio.Event)
        started3 = client.portal.call(asyncio.Event)

        async def driver_factory_3(agent_id: str, turn: Any, ref: str | None) -> _FakeDriver:
            drv = _FakeDriver(gate=gate3, started=started3)
            shutdown_drivers.append(drv)
            return drv

        monkeypatch.setattr(app.state.agent.agents, "driver", driver_factory_3)
        assert client.post(f"/api/sessions/{sid3}/review").status_code == 202
        client.portal.call(_wait_event, started3)

    assert len(shutdown_drivers) == 1 and shutdown_drivers[0].closed is True


def test_review_staleness_ignores_stale_facts_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for client in _make_client(tmp_path):
        repo = make_repo(tmp_path / "repo")
        (repo / "app.py").write_text("v = 1\n")
        git(repo, "add", "app.py")
        git(repo, "commit", "-qm", "Add app")
        initial_tree = git(repo, "rev-parse", "HEAD^{tree}")

        made = client.post(
            "/api/sessions",
            json={"workspace_path": str(repo), "agent_id": "codex", "own_copy": True},
        ).json()
        sid = made["id"]
        copy = Path(made["workspace_path"])
        base = f"/api/sessions/{sid}"
        app = client.app  # type: ignore[attr-defined]
        record = app.state.work.record_of(sid)
        assert record is not None
        monkeypatch.setattr(
            app.state.agent.agents,
            "infos",
            lambda: [AgentInfo(id="claude", name="Claude Code", state="ready")],
        )

        # Case A: facts.tree is stale (T1) with live.is_stale=False when disk already has T2.
        (copy / "app.py").write_text("v = 2\n")
        record.facts = Facts(is_repo=True, tree=initial_tree)
        app.state.work.live(sid).is_stale = False

        async def clean_driver(agent_id: str, turn: Any, ref: str | None) -> _FakeDriver:
            async def emit(text: str, images: list[str]) -> None:
                await turn.say('{"summary": "Reviewed v2.", "notes": []}')

            return _FakeDriver(on_prompt=emit)

        monkeypatch.setattr(app.state.agent.agents, "driver", clean_driver)
        assert client.post(f"{base}/review").status_code == 202
        done = _wait_review(client, sid, {"done", "failed"})
        assert done["state"] == "done"
        assert done["tree"] != initial_tree
        assert done["is_stale"] is False

        # Case B: facts.tree still holds T2 with live.is_stale=False when disk changes to T3 mid-review.
        record.facts = Facts(is_repo=True, tree=done["tree"])
        app.state.work.live(sid).is_stale = False

        async def editing_driver(agent_id: str, turn: Any, ref: str | None) -> _FakeDriver:
            async def emit(text: str, images: list[str]) -> None:
                (copy / "app.py").write_text("v = 3\n")
                await turn.say('{"summary": "Reviewed stale.", "notes": []}')

            return _FakeDriver(on_prompt=emit)

        monkeypatch.setattr(app.state.agent.agents, "driver", editing_driver)
        assert client.post(f"{base}/review").status_code == 202
        done2 = _wait_review(client, sid, {"done", "failed"})
        assert done2["state"] == "done"
        assert done2["is_stale"] is True

        # GET /changes ignores stale facts.tree once live.is_stale is True.
        record.review = ChangeReview(state="done", agent_id="claude", tree=done["tree"], is_stale=False, summary="Ok.")
        record.facts = Facts(is_repo=True, tree=done["tree"])
        app.state.work.live(sid).is_stale = True
        changes = client.get(f"{base}/changes").json()
        assert changes["review"]["is_stale"] is True


def test_orphan_running_review_cleared_and_ephemeral_errors_handled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for client in _make_client(tmp_path):
        repo = make_repo(tmp_path / "repo")
        (repo / "app.py").write_text("x = 1\n")
        git(repo, "add", "app.py")
        git(repo, "commit", "-qm", "Add app")

        made = client.post(
            "/api/sessions",
            json={"workspace_path": str(repo), "agent_id": "codex", "own_copy": True},
        ).json()
        sid = made["id"]
        copy = Path(made["workspace_path"])
        (copy / "app.py").write_text("x = 2\n")
        base = f"/api/sessions/{sid}"
        app = client.app  # type: ignore[attr-defined]
        assert client.portal is not None
        listener = _attach_listener(client, sid)
        record = app.state.work.record_of(sid)
        assert record is not None

        # Simulate a persisted running review after helper restart with no active task in _runs.
        record.review = ChangeReview(state="running", agent_id="claude", tree="abc")
        client.portal.call(app.state.db.save_work, sid, record.model_dump_json(exclude_defaults=True))
        cleared = client.delete(f"{base}/review")
        assert cleared.status_code == 200
        assert cleared.json()["state"] == "cancelled"
        saved_work = client.portal.call(app.state.db.load_work)
        assert json.loads(saved_work[sid])["review"]["state"] == "cancelled"
        events = _wait_review_events(listener, lambda evs: any(e["state"] == "cancelled" for e in evs))
        assert events[-1]["state"] == "cancelled"

        # GitProblem from _git_bytes inside _ephemeral_tree returns None and keeps routes healthy.
        async def broken_git_bytes(*args: Any, **kwargs: Any) -> bytes:
            raise GitProblem("rev-parse failed")

        monkeypatch.setattr(work_review, "_git_bytes", broken_git_bytes)
        assert client.portal.call(work_review._ephemeral_tree, str(copy)) is None
        record.facts = None
        record.review = ChangeReview(state="running", agent_id="claude", tree="abc")
        assert client.get(f"{base}/changes").status_code == 200
        cancel_resp = client.delete(f"{base}/review")
        assert cancel_resp.status_code == 200 and cancel_resp.json()["state"] == "cancelled"

        # Exceptions from _is_stale during finalization do not leave reviews stuck running.
        reviewer = app.state.reviewer

        async def exploding_is_stale(*args: Any, **kwargs: Any) -> bool:
            raise GitProblem("broken repo")

        monkeypatch.setattr(reviewer, "_is_stale", exploding_is_stale)
        monkeypatch.setattr(
            app.state.agent.agents,
            "infos",
            lambda: [AgentInfo(id="claude", name="Claude Code", state="ready")],
        )

        async def ok_driver(agent_id: str, turn: Any, ref: str | None) -> _FakeDriver:
            async def emit(text: str, images: list[str]) -> None:
                await turn.say('{"summary": "Still done.", "notes": []}')

            return _FakeDriver(on_prompt=emit)

        monkeypatch.setattr(app.state.agent.agents, "driver", ok_driver)
        assert client.post(f"{base}/review").status_code == 202
        assert _wait_review(client, sid, {"done", "failed"})["state"] == "done"

        async def fail_driver(agent_id: str, turn: Any, ref: str | None) -> _FakeDriver:
            return _FakeDriver(error=AgentProblem("boom"))

        monkeypatch.setattr(app.state.agent.agents, "driver", fail_driver)
        assert client.post(f"{base}/review").status_code == 202
        assert _wait_review(client, sid, {"done", "failed"})["state"] == "failed"


def test_concurrent_start_and_cancel_respect_generation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "repo")
    (repo / "app.py").write_text("x = 1\n")
    git(repo, "add", "app.py")
    git(repo, "commit", "-qm", "Add app")
    (repo / "app.py").write_text("x = 2\n")

    for client in _make_client(tmp_path):
        made = client.post("/api/sessions", json={"workspace_path": str(repo), "agent_id": "codex"}).json()
        sid = made["id"]
        app = client.app  # type: ignore[attr-defined]
        record = app.state.work.record_of(sid)
        assert record is not None
        record.root = str(repo)
        record.touched = ["app.py"]
        assert client.portal is not None
        session = client.portal.call(app.state.db.get_session, sid)
        assert session is not None
        reviewer = WorkReviewer(app.state.agent, app.state.work)
        monkeypatch.setattr(
            app.state.agent.agents,
            "infos",
            lambda: [AgentInfo(id="claude", name="Claude Code", state="ready")],
        )

        async def run_cases() -> None:
            orig_changes = work_review.get_workspace_git_changes
            blocked = asyncio.Event()
            release = asyncio.Event()
            block_first = True
            driver_calls = 0

            async def slow_changes(path: str, **kwargs: Any) -> dict[str, Any]:
                nonlocal block_first
                if block_first:
                    block_first = False
                    blocked.set()
                    await release.wait()
                return await orig_changes(path, **kwargs)

            async def driver_factory(agent_id: str, turn: Any, ref: str | None) -> _FakeDriver:
                nonlocal driver_calls
                driver_calls += 1

                async def emit(text: str, images: list[str]) -> None:
                    await turn.say('{"summary": "Review B.", "notes": []}')

                return _FakeDriver(on_prompt=emit)

            monkeypatch.setattr(work_review, "get_workspace_git_changes", slow_changes)
            monkeypatch.setattr(app.state.agent.agents, "driver", driver_factory)

            # Case A: DELETE arrives while start() is stalled before _session_lock.
            task_a = asyncio.create_task(reviewer.start(session))
            await asyncio.wait_for(blocked.wait(), 5.0)
            cancelled = await reviewer.cancel(session)
            assert cancelled.state == "idle"
            release.set()
            with pytest.raises(work_review.ReviewConflict, match=words.REVIEW_SUPERSEDED):
                await task_a
            assert driver_calls == 0

            # Case B: start() A stalls while start() B finishes; A must not overwrite B.
            blocked.clear()
            release.clear()
            block_first = True
            task_a2 = asyncio.create_task(reviewer.start(session))
            await asyncio.wait_for(blocked.wait(), 5.0)
            started_b = await reviewer.start(session)
            assert started_b.state == "running"
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                rec = app.state.work.record_of(sid)
                if rec is not None and rec.review is not None and rec.review.state == "done":
                    break
                await asyncio.sleep(0.02)
            release.set()
            with pytest.raises(work_review.ReviewConflict, match=words.REVIEW_SUPERSEDED):
                await task_a2
            rec = app.state.work.record_of(sid)
            assert rec is not None and rec.review is not None
            assert rec.review.state == "done" and rec.review.summary == "Review B."

            # Case C: a rejected start() must not supersede an earlier valid in-flight start().
            blocked.clear()
            release.clear()
            block_first = True
            task_a3 = asyncio.create_task(reviewer.start(session))
            await asyncio.wait_for(blocked.wait(), 5.0)
            with pytest.raises(work_review.ReviewConflict):
                await reviewer.start(session, agent_id="missing")
            release.set()
            started_a3 = await task_a3
            assert started_a3.state == "running"
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                rec = app.state.work.record_of(sid)
                if rec is not None and rec.review is not None and rec.review.state == "done":
                    break
                await asyncio.sleep(0.02)
            rec = app.state.work.record_of(sid)
            assert rec is not None and rec.review is not None and rec.review.state == "done"

        client.portal.call(run_cases)


def test_cancel_propagates_caller_cancellation_and_waits_for_driver_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert work_review._REVIEW_CANCEL_WAIT_SECONDS >= 10.0
    repo = make_repo(tmp_path / "repo")
    (repo / "app.py").write_text("x = 1\n")
    git(repo, "add", "app.py")
    git(repo, "commit", "-qm", "Add app")
    (repo / "app.py").write_text("x = 2\n")

    for client in _make_client(tmp_path):
        made = client.post("/api/sessions", json={"workspace_path": str(repo), "agent_id": "codex"}).json()
        sid = made["id"]
        app = client.app  # type: ignore[attr-defined]
        record = app.state.work.record_of(sid)
        assert record is not None
        record.root = str(repo)
        record.touched = ["app.py"]
        assert client.portal is not None
        session = client.portal.call(app.state.db.get_session, sid)
        assert session is not None
        reviewer = WorkReviewer(app.state.agent, app.state.work)
        monkeypatch.setattr(
            app.state.agent.agents,
            "infos",
            lambda: [AgentInfo(id="claude", name="Claude Code", state="ready")],
        )

        async def run_case() -> None:
            started = asyncio.Event()
            gate = asyncio.Event()
            close_entered = asyncio.Event()
            allow_close = asyncio.Event()
            close_cancelled = False

            class _SlowCloseDriver(_FakeDriver):
                async def close(self) -> None:
                    nonlocal close_cancelled
                    close_entered.set()
                    try:
                        await allow_close.wait()
                    except asyncio.CancelledError:
                        close_cancelled = True
                        raise
                    self.closed = True

            drv = _SlowCloseDriver(gate=gate, started=started)

            async def driver_factory(agent_id: str, turn: Any, ref: str | None) -> _FakeDriver:
                return drv

            monkeypatch.setattr(app.state.agent.agents, "driver", driver_factory)
            await reviewer.start(session)
            await asyncio.wait_for(started.wait(), 5.0)

            cancel_task = asyncio.create_task(reviewer.cancel(session))
            await asyncio.wait_for(close_entered.wait(), 5.0)
            cancel_task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await cancel_task

            allow_close.set()
            await reviewer.close()
            assert drv.closed is True
            assert close_cancelled is False

        client.portal.call(run_case)


def test_local_review_preserves_scrubbed_engine_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "sk-live-engine-err-334455"
    lm = MockLMStudioClient(loaded_models=["muse-glimmer-1.5-30b-mlx"])
    for client in _make_client(tmp_path, lmstudio=lm):
        repo = make_repo(tmp_path / "repo")
        (repo / ".gitignore").write_text(".env\n")
        (repo / "app.py").write_text("x = 1\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", "Add app")
        (repo / ".env").write_text(f"API_KEY={secret}\n")
        (repo / "app.py").write_text("x = 2\n")

        made = client.post(
            "/api/sessions",
            json={"workspace_path": str(repo), "agent_id": "local", "model_id": "muse-glimmer-1.5-30b-mlx"},
        ).json()
        sid = made["id"]
        app = client.app  # type: ignore[attr-defined]
        record = app.state.work.record_of(sid)
        assert record is not None
        record.root = str(repo)
        record.touched = ["app.py"]

        async def oom_stream(*args: Any, **kwargs: Any) -> Any:
            raise EngineError(f"Not enough memory for {secret}.")
            yield  # pragma: no cover

        monkeypatch.setattr(lm, "stream_chat_completion", oom_stream)
        assert client.post(f"/api/sessions/{sid}/review").status_code == 202
        failed = _wait_review(client, sid, {"done", "failed"})
        assert failed["state"] == "failed"
        assert failed["summary"] == "Not enough memory for (hidden: API_KEY)."
        assert secret not in failed["summary"]


def test_changes_for_withholds_stale_guard_findings_after_ephemeral_refresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for client in _make_client(tmp_path):
        repo = make_repo(tmp_path / "repo")
        (repo / "app.py").write_text("v = 1\n")
        git(repo, "add", "app.py")
        git(repo, "commit", "-qm", "Add app")
        old_tree = git(repo, "rev-parse", "HEAD^{tree}")

        made = client.post(
            "/api/sessions",
            json={"workspace_path": str(repo), "agent_id": "codex", "own_copy": True},
        ).json()
        sid = made["id"]
        copy = Path(made["workspace_path"])
        (copy / "app.py").write_text("v = 2\n")
        app = client.app  # type: ignore[attr-defined]
        record = app.state.work.record_of(sid)
        assert record is not None
        record.guard_tree = old_tree
        record.guard_findings = [
            GuardFinding(id="g1", path="app.py", name="test_x", kind="always_true", clear=True)
        ]
        record.review = ChangeReview(state="done", agent_id="claude", tree="mismatch-tree", summary="Old.")

        async def lagging_look(*args: Any, **kwargs: Any) -> Facts:
            return Facts(is_repo=True, tree=old_tree)

        monkeypatch.setattr(app.state.work, "look", lagging_look)
        changes = client.get(f"/api/sessions/{sid}/changes").json()
        assert changes["tree"] != old_tree
        assert changes["guard_findings"] == []
        assert changes["review"]["is_stale"] is True

        # Neither a failed disk check nor old engine facts establish that the review still applies.
        async def unavailable(workspace_path: str) -> None:
            return None

        monkeypatch.setattr(work_review, "_ephemeral_tree", unavailable)
        record.review = ChangeReview(state="done", agent_id="claude", tree=old_tree, summary="Old.")
        app.state.work.live(sid).is_stale = True
        unknown = client.get(f"/api/sessions/{sid}/changes").json()
        assert unknown["tree"] is None
        assert unknown["guard_findings"] == []
        assert unknown["review"]["is_stale"] is True


def test_review_redacts_hardcoded_secrets_without_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sk = "sk-live-hardcoded-11223344"
    ghp = "ghp_1234567890abcdefghijklmnop"
    akia = "AKIAIOSFODNN7EXAMPLE"
    dsn = "postgres://admin:supersecretpw@db.internal/app"
    pem = "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA1234567890\n-----END RSA PRIVATE KEY-----"
    for client in _make_client(tmp_path):
        repo = make_repo(tmp_path / "repo")
        (repo / "app.py").write_text("x = 1\n")
        git(repo, "add", "app.py")
        git(repo, "commit", "-qm", "Add app")
        made = client.post(
            "/api/sessions",
            json={"workspace_path": str(repo), "agent_id": "codex", "own_copy": True},
        ).json()
        sid = made["id"]
        copy = Path(made["workspace_path"])
        (copy / "app.py").write_text(
            f'A = "{sk}"\nB = "{ghp}"\nC = "{akia}"\nD = "{dsn}"\nE = """{pem}"""\n'
        )
        app = client.app  # type: ignore[attr-defined]
        listener = _attach_listener(client, sid)
        outbound: list[str] = []
        monkeypatch.setattr(
            app.state.agent.agents,
            "infos",
            lambda: [AgentInfo(id="claude", name="Claude Code", state="ready")],
        )

        async def echo_driver(agent_id: str, turn: Any, ref: str | None) -> _FakeDriver:
            async def emit(text: str, images: list[str]) -> None:
                outbound.append(text)
                ansi_sk = "sk-\x1b[31mlive-hardcoded-11223344\x1b[0m"
                reply = json.dumps(
                    {
                        "summary": f"Found {ansi_sk} and {ghp}",
                        "notes": [{"path": "app.py", "line": 3, "kind": "risk", "text": f"{akia} {dsn} {pem}"}],
                    }
                )
                await turn.say(reply)

            return _FakeDriver(on_prompt=emit)

        monkeypatch.setattr(app.state.agent.agents, "driver", echo_driver)
        assert client.post(f"/api/sessions/{sid}/review").status_code == 202
        done = _wait_review(client, sid, {"done", "failed"})
        assert done["state"] == "done"
        ws_events = _wait_review_events(listener, lambda evs: any(e["state"] == "done" for e in evs))
        assert client.portal is not None
        saved_work = client.portal.call(app.state.db.load_work)[sid]
        for haystack in (outbound[0], json.dumps(done), json.dumps(ws_events), saved_work):
            for secret in (sk, ghp, akia, "supersecretpw", "MIIEowIBAAKCAQEA1234567890"):
                assert secret not in haystack


def test_interrupted_running_review_reconciled_on_restart(tmp_path: Path) -> None:
    db_path = tmp_path / "home" / "shared.db"
    repo = make_repo(tmp_path / "repo")
    (repo / "app.py").write_text("x = 1\n")
    git(repo, "add", "app.py")
    git(repo, "commit", "-qm", "Add app")

    app1 = create_app(
        config=ServerConfig(token=TOKEN, default_workspace=str(tmp_path)),
        db=Database(db_path),
        lmstudio=MockLMStudioClient(),
        enable_mdns=False,
        enable_wormhole=False,
    )
    with TestClient(app1, client=("127.0.0.1", 50000)) as client1:
        client1.headers["Authorization"] = f"Bearer {TOKEN}"
        made = client1.post(
            "/api/sessions",
            json={"workspace_path": str(repo), "agent_id": "codex", "own_copy": True},
        ).json()
        sid = made["id"]
        record = app1.state.work.record_of(sid)
        assert record is not None
        record.review = ChangeReview(state="running", agent_id="claude", tree="abc")
        assert client1.portal is not None
        client1.portal.call(app1.state.db.save_work, sid, record.model_dump_json(exclude_defaults=True))

    app2 = create_app(
        config=ServerConfig(token=TOKEN, default_workspace=str(tmp_path)),
        db=Database(db_path),
        lmstudio=MockLMStudioClient(),
        enable_mdns=False,
        enable_wormhole=False,
    )
    with TestClient(app2, client=("127.0.0.1", 50000)) as client2:
        client2.headers["Authorization"] = f"Bearer {TOKEN}"
        changes = client2.get(f"/api/sessions/{sid}/changes").json()
        assert changes["review"]["state"] == "cancelled"
        assert client2.portal is not None
        saved = json.loads(client2.portal.call(app2.state.db.load_work)[sid])
        assert saved["review"]["state"] == "cancelled"


def test_local_review_closes_stream_at_output_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lm = MockLMStudioClient(loaded_models=["muse-glimmer-1.5-30b-mlx"])
    for client in _make_client(tmp_path, lmstudio=lm):
        repo = make_repo(tmp_path / "repo")
        (repo / "app.py").write_text("x = 1\n")
        git(repo, "add", "app.py")
        git(repo, "commit", "-qm", "Add app")
        (repo / "app.py").write_text("x = 2\n")
        made = client.post(
            "/api/sessions",
            json={"workspace_path": str(repo), "agent_id": "local", "model_id": "muse-glimmer-1.5-30b-mlx"},
        ).json()
        sid = made["id"]
        app = client.app  # type: ignore[attr-defined]
        record = app.state.work.record_of(sid)
        assert record is not None
        record.root = str(repo)
        record.touched = ["app.py"]

        yielded = 0
        closed = False

        async def runaway_stream(*args: Any, **kwargs: Any) -> Any:
            nonlocal yielded, closed
            try:
                for _ in range(50):
                    yielded += 1
                    yield StreamEvent(kind="content_delta", text="a" * 50_000)
                yield StreamEvent(kind="done", finish_reason="stop")
            finally:
                closed = True

        monkeypatch.setattr(lm, "stream_chat_completion", runaway_stream)
        assert client.post(f"/api/sessions/{sid}/review").status_code == 202
        done = _wait_review(client, sid, {"done", "failed"})
        assert done["state"] == "done"
        assert yielded == 4
        assert closed is True
