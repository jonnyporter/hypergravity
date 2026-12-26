"""Agreed state, failed tries, check round fields, and project rounds."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from office import Asks, git, make_repo, own_surroundings  # noqa: F401
from pydantic import ValidationError

from hypergravity_server import words, work_agreed
from hypergravity_server.callers import FROM_AN_AGENT
from hypergravity_server.config import ServerConfig
from hypergravity_server.db import Database
from hypergravity_server.engine import Engine
from hypergravity_server.files.net import Nets
from hypergravity_server.git_run import GitProblem
from hypergravity_server.lmstudio import LMStudioClient
from hypergravity_server.main import create_app
from hypergravity_server.models import Asked, SessionSummary, WorkChecks
from hypergravity_server.projects import ChosenCheck, Project, Projects
from hypergravity_server.work import (
    FAILED_TRIES_LIMIT,
    Agreed,
    ChangeReview,
    Facts,
    FailedTry,
    GuardFinding,
    ReadFirst,
    WorkRecord,
)
from hypergravity_server.work_agreed import MAX_AGREED_ITEM_LENGTH, AgreedConflict, AgreedMissing, WorkAgreed
from hypergravity_server.work_checks import CheckList, Checking, WorkChecker
from hypergravity_server.work_keeper import WorkKeeper

TOKEN = "key-of-some-length"


class _StubCallers:
    def __init__(self, result: str | None = None) -> None:
        self.result = result

    async def problem(self, host: str, port: int) -> str | None:
        return self.result


def _make_client(tmp_path: Path, *, callers: _StubCallers | None = None) -> Iterator[TestClient]:
    app = create_app(
        config=ServerConfig(token=TOKEN, default_workspace=str(tmp_path)),
        db=Database(tmp_path / "home" / "test.db"),
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        enable_mdns=False,
        enable_wormhole=False,
        callers=callers,  # type: ignore[arg-type]
    )
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        client.headers["Authorization"] = f"Bearer {TOKEN}"
        yield client


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    yield from _make_client(tmp_path)


def _session(tmp_path: Path, client: TestClient, *, name: str = "repo") -> tuple[Path, dict[str, Any]]:
    repo = make_repo(tmp_path / name)
    made = client.post("/api/sessions", json={"workspace_path": str(repo), "model_id": "m"}).json()
    return repo, made


def test_asked_and_work_checks_round_fields_and_defaults() -> None:
    plain = Asked(do="fix_checks")
    assert plain.round is None and plain.of_rounds is None and plain.auto is False
    assert plain.model_dump() == {"do": "fix_checks", "branch": None}
    assert Asked.model_validate_json('{"do": "fix_checks", "branch": null}') == plain

    auto_fix = Asked(do="fix_checks", round=2, of_rounds=3, auto=True)
    raw = auto_fix.model_dump_json()
    assert Asked.model_validate_json(raw) == auto_fix
    assert auto_fix.model_dump() == {"do": "fix_checks", "branch": None, "round": 2, "of_rounds": 3, "auto": True}
    assert Asked(do="fix_checks", round=0).model_dump()["round"] == 0

    checks = WorkChecks.model_validate_json('{"state": "failed", "failed": 2}')
    assert (checks.guard_blocked, checks.guard_warned, checks.fix_round, checks.fix_rounds) == (0, 0, 0, 3)
    full = WorkChecks(state="failed", failed=1, guard_blocked=2, guard_warned=1, fix_round=2, fix_rounds=3)
    assert WorkChecks.model_validate_json(full.model_dump_json()) == full


def test_project_rounds_clamp_and_reject_bool() -> None:
    assert Project().rounds == 3
    assert Project.model_validate_json("{}").rounds == 3
    assert Project(rounds=-4).rounds == 0
    assert Project(rounds=0).rounds == 0
    assert Project(rounds=2).rounds == 2
    assert Project(rounds=9).rounds == 3
    with pytest.raises(ValidationError):
        Project(rounds=True)  # type: ignore[arg-type]


async def test_work_record_persists_agreed_failed_tries_and_review_fields(tmp_path: Path) -> None:
    db = Database(tmp_path / "home" / "test.db")
    await db.init()
    session = await db.create_session(title="Test", workspace_path=str(tmp_path), model_id="m")

    tries = [
        FailedTry(id=f"ft{i}", at="2026-12-25T17:00:00Z", agent_id="codex", summary=f"Try {i}", reason="failed", files=["a.py"], kind="check")
        for i in range(FAILED_TRIES_LIMIT + 12)
    ]
    finding = GuardFinding(
        id="g1",
        path="auth.test.ts",
        name="test_valid",
        kind="always_true",
        clear=True,
        before="expect(valid).toBe(true)",
        after="expect(true).toBe(true)",
        before_line=10,
        after_line=10,
        fact="Check passes regardless of result.",
    )
    record = WorkRecord(
        folder=str(tmp_path),
        fix_round=2,
        fix_tree="abc123",
        agreed=Agreed(goal="Keep dates", decisions=["ISO-8601"], boundaries=["Keep tests"], checks=["pytest"], revision=3, updated_at="2026-12-25T17:00:00Z"),
        failed_tries=tries,
        guard_tree="abc123",
        guard_findings=[finding],
        read_first=ReadFirst(total=12, base="b1", tree="abc123"),
        review=ChangeReview(state="done", agent_id="claude", tree="abc123", summary="Looks fine."),
        fine_marks={"a.txt": "deadbeef"},
        excluded_parts={"a.txt": ["h1", "h2"]},
    )
    await db.save_work(session.id, record.model_dump_json(exclude_defaults=True))
    loaded = WorkRecord.model_validate_json((await db.load_work())[session.id])
    assert loaded.fix_round == 2 and loaded.fix_tree == "abc123"
    assert loaded.agreed is not None and loaded.agreed.goal == "Keep dates"
    assert loaded.agreed.decisions == ["ISO-8601"] and loaded.agreed.boundaries == ["Keep tests"]
    assert loaded.agreed.checks == ["pytest"] and loaded.agreed.revision == 3
    assert len(loaded.failed_tries) == FAILED_TRIES_LIMIT
    assert loaded.failed_tries[0].id == "ft12" and loaded.failed_tries[-1].id == f"ft{FAILED_TRIES_LIMIT + 11}"
    assert loaded.guard_tree == "abc123" and loaded.guard_findings == [finding]
    assert loaded.read_first is not None and loaded.read_first.total == 12
    assert loaded.review is not None and loaded.review.summary == "Looks fine."
    assert loaded.fine_marks == {"a.txt": "deadbeef"}
    assert loaded.excluded_parts == {"a.txt": ["h1", "h2"]}

    empty = WorkRecord.model_validate_json("{}")
    assert empty.agreed is None and empty.failed_tries == [] and empty.fix_round == 0 and empty.fix_tree is None
    assert empty.guard_findings == [] and empty.fine_marks == {} and empty.excluded_parts == {}


async def test_project_rounds_persist_and_checklist_reports_rounds_and_matching_guard(tmp_path: Path) -> None:
    db = Database(tmp_path / "home" / "test.db")
    await db.init()
    projects = Projects(db)
    await projects.start()
    assert projects.of(str(tmp_path)).rounds == 3
    await projects.change(str(tmp_path), rounds=0)
    reloaded = Projects(db)
    await reloaded.start()
    assert reloaded.of(str(tmp_path)).rounds == 0

    session = SessionSummary(id="s1", title="Test", workspace_path=str(tmp_path), model_id="m", created_at="", updated_at="")
    finding = GuardFinding(id="g1", path="a_test.py", name="test_a", kind="removed", clear=True)
    record = WorkRecord(folder=str(tmp_path), project=str(tmp_path), facts=Facts(tree="t2"), guard_tree="t1", guard_findings=[finding])

    class _Keeper:
        def project_of(self, s: SessionSummary) -> str:
            return str(tmp_path)

        def record_of(self, sid: str) -> WorkRecord | None:
            return record

        def live(self, sid: str) -> Any:
            return type("L", (), {"checking": None})()

    engine = Engine()
    engine.ask = AsyncMock(return_value={"checks": []})  # type: ignore[method-assign]
    checker = WorkChecker(None, engine, reloaded, _Keeper())  # type: ignore[arg-type]
    stale = await checker.listed(session)
    assert isinstance(stale, CheckList) and stale.rounds == 0 and stale.guard_findings == []
    record.guard_tree = "t2"
    fresh = await checker.listed(session)
    assert fresh.rounds == 0 and fresh.guard_findings == [finding]


def test_patch_project_saves_and_clamps_rounds(tmp_path: Path, client: TestClient) -> None:
    repo = make_repo(tmp_path / "repo")
    first = client.get("/api/project", params={"path": str(repo)})
    assert first.status_code == 200 and first.json()["rounds"] == 3

    zero = client.patch("/api/project", params={"path": str(repo)}, json={"rounds": 0})
    assert zero.status_code == 200 and zero.json()["rounds"] == 0
    assert client.get("/api/project", params={"path": str(repo)}).json()["rounds"] == 0

    high = client.patch("/api/project", params={"path": str(repo)}, json={"rounds": 9})
    assert high.status_code == 200 and high.json()["rounds"] == 3
    low = client.patch("/api/project", params={"path": str(repo)}, json={"rounds": -2})
    assert low.status_code == 200 and low.json()["rounds"] == 0
    bad = client.patch("/api/project", params={"path": str(repo)}, json={"rounds": True})
    assert bad.status_code == 422


def test_agreed_routes_revision_checks_and_failed_tries(tmp_path: Path, client: TestClient) -> None:
    repo, made = _session(tmp_path, client)
    url = f"/api/sessions/{made['id']}/agreed"
    assert client.get("/api/sessions/missing/agreed").status_code == 404

    initial = client.get(url)
    assert initial.status_code == 200
    assert initial.json()["revision"] == 1
    assert initial.json()["goal"] == "" and initial.json()["checks"] == [] and initial.json()["failed_tries"] == []

    # Missing or boolean revision is rejected.
    assert client.patch(url, json={"goal": "Keep dates"}).status_code == 422
    assert client.patch(url, json={"revision": True, "goal": "Keep dates"}).status_code == 422
    # Oversized decision or boundary items are rejected.
    assert client.patch(url, json={"revision": 1, "decisions": ["x" * (MAX_AGREED_ITEM_LENGTH + 1)]}).status_code == 422
    assert client.patch(url, json={"revision": 1, "boundaries": ["x" * (MAX_AGREED_ITEM_LENGTH + 1)]}).status_code == 422

    # First edit succeeds and bumps revision.
    saved = client.patch(
        url,
        json={
            "revision": 1,
            "goal": "Keep dates before 1970",
            "decisions": ["Use ISO-8601", "  "],
            "boundaries": ["Keep existing tests unchanged"],
        },
    )
    assert saved.status_code == 200
    body = saved.json()
    assert body["revision"] == 2
    assert body["goal"] == "Keep dates before 1970"
    assert body["decisions"] == ["Use ISO-8601"]
    assert body["boundaries"] == ["Keep existing tests unchanged"]
    assert body["updated_at"]

    # Stale revision returns 409 and keeps the saved state.
    stale = client.patch(url, json={"revision": 1, "goal": "Overwrite"})
    assert stale.status_code == 409
    assert stale.json()["agreed"]["goal"] == "Keep dates before 1970"
    assert stale.json()["agreed"]["revision"] == 2

    # Editing checks goes through choose_in and updates Project.checks.
    app = client.app  # type: ignore[attr-defined]
    fake_engine = app.state.work.checker._engine

    async def fake_ask(what: str, **given: Any) -> dict[str, Any]:
        if what == "checks":
            return {"checks": [{"id": "c_pytest", "name": "pytest", "command": "pytest -q", "folder": ""}]}
        if what == "save_check":
            return {"id": "c_custom", "name": given.get("name") or given["command"], "command": given["command"], "folder": given.get("folder", "")}
        raise AssertionError(f"Unexpected engine call: {what}")

    fake_engine.ask = fake_ask
    stale_checks = client.patch(url, json={"revision": 1, "checks": ["c_pytest"]})
    assert stale_checks.status_code == 409
    assert app.state.projects.of(str(repo)).checks == []

    bad_check = client.patch(url, json={"revision": 2, "checks": ["no_such_check"]})
    assert bad_check.status_code == 409
    assert client.get(url).json()["revision"] == 2

    with_checks = client.patch(url, json={"revision": 2, "checks": ["c_pytest", {"command": "ruff check", "name": "ruff"}]})
    assert with_checks.status_code == 200
    assert with_checks.json()["revision"] == 3
    assert with_checks.json()["checks"] == ["pytest", "ruff"]
    assert [check.id for check in app.state.projects.of(str(repo)).checks] == ["c_pytest", "c_custom"]

    # Check names returned by GET /agreed round-trip into PATCH /agreed.
    round_trip = client.patch(url, json={"revision": 3, "goal": "Round-trip checks", "checks": client.get(url).json()["checks"]})
    assert round_trip.status_code == 200
    assert round_trip.json()["revision"] == 4
    assert round_trip.json()["checks"] == ["pytest", "ruff"]

    # Ambiguous check names are rejected; exact IDs still select the right check.
    async def dup_ask(what: str, **given: Any) -> dict[str, Any]:
        if what == "checks":
            return {
                "checks": [
                    {"id": "c_dup_1", "name": "dup", "command": "true", "folder": ""},
                    {"id": "c_dup_2", "name": "dup", "command": "true", "folder": "sub"},
                ]
            }
        raise AssertionError(f"Unexpected engine call: {what}")

    fake_engine.ask = dup_ask
    ambiguous = client.patch(url, json={"revision": 4, "checks": ["dup"]})
    assert ambiguous.status_code == 409
    assert client.get(url).json()["revision"] == 4
    by_id = client.patch(url, json={"revision": 4, "checks": ["c_dup_2"]})
    assert by_id.status_code == 200
    assert [check.id for check in app.state.projects.of(str(repo)).checks] == ["c_dup_2"]

    # Recording and clearing failed tries.
    record = app.state.work.record_of(made["id"])
    assert record is not None
    record.failed_tries = [
        FailedTry(id="ft1", at="2026-12-25T17:30:00Z", agent_id="codex", summary="First", reason="fail", files=["a.txt"], kind="check"),
        FailedTry(id="ft2", at="2026-12-25T17:35:00Z", agent_id="codex", summary="Second", reason="fail", files=["b.txt"], kind="check"),
    ]
    cleared = client.patch(url, json={"revision": 5, "clear_failed_try_id": "ft1"})
    assert cleared.status_code == 200
    assert cleared.json()["revision"] == 6
    assert [item["id"] for item in cleared.json()["failed_tries"]] == ["ft2"]
    assert app.state.agreed._locks == {}


def test_agreed_check_names_are_scrubbed_on_save_get_and_conflict(tmp_path: Path, client: TestClient) -> None:
    repo, made = _session(tmp_path, client)
    secret = "sk-live-check-998877665544"
    (repo / ".gitignore").write_text(".env\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "Ignore env")
    (repo / ".env").write_text(f"API_KEY={secret}\n")

    app = client.app  # type: ignore[attr-defined]
    saved_checks: list[dict[str, Any]] = []

    async def fake_ask(what: str, **given: Any) -> dict[str, Any]:
        if what == "checks":
            return {"checks": list(saved_checks)}
        if what == "save_check":
            entry = {
                "id": f"c_custom_{len(saved_checks) + 1}",
                "name": given.get("name") or given["command"],
                "command": given["command"],
                "folder": given.get("folder", ""),
            }
            saved_checks.append(entry)
            return entry
        raise AssertionError(f"Unexpected engine call: {what}")

    app.state.work.checker._engine.ask = fake_ask
    url = f"/api/sessions/{made['id']}/agreed"

    bad_cmd = client.patch(
        url,
        json={"revision": 1, "checks": [{"command": f"API_KEY={secret} pytest"}]},
    )
    assert bad_cmd.status_code == 409
    assert bad_cmd.json()["detail"] == words.CHECK_HAS_SECRET
    assert secret not in bad_cmd.text
    assert saved_checks == []
    assert app.state.projects.of(str(repo)).checks == []
    assert secret not in app.state.projects.of(str(repo)).model_dump_json()

    bad_folder = client.patch(
        url,
        json={"revision": 1, "checks": [{"command": "pytest", "folder": f"sub/{secret}"}]},
    )
    assert bad_folder.status_code == 409
    assert bad_folder.json()["detail"] == words.CHECK_HAS_SECRET
    assert secret not in bad_folder.text
    assert saved_checks == []
    assert app.state.projects.of(str(repo)).checks == []

    saved = client.patch(
        url,
        json={"revision": 1, "checks": [{"command": "ruff check", "name": f"lint {secret}"}]},
    )
    assert saved.status_code == 200
    assert secret not in saved.text
    assert secret not in saved_checks[0]["name"]
    assert secret not in app.state.projects.of(str(repo)).model_dump_json()

    got = client.get(url)
    assert got.status_code == 200 and secret not in got.text

    conflict = client.patch(url, json={"revision": 1, "goal": "stale"})
    assert conflict.status_code == 409 and secret not in conflict.text

    # Echoing back the scrubbed names succeeds.
    echoed = client.patch(url, json={"revision": 2, "checks": got.json()["checks"]})
    assert echoed.status_code == 200 and secret not in echoed.text

    # A raw secret check name stored earlier outside WorkAgreed is scrubbed on GET, conflict, and PATCH.
    saved_checks.append({"id": "c_raw", "name": f"raw {secret}", "command": "true", "folder": ""})
    app.state.projects._known[str(repo)] = Project(
        checks=[ChosenCheck(id="c_raw", name=f"raw {secret}", command="true")]
    )
    raw_got = client.get(url)
    assert raw_got.status_code == 200 and secret not in raw_got.text
    raw_conflict = client.patch(url, json={"revision": 1, "goal": "stale"})
    assert raw_conflict.status_code == 409 and secret not in raw_conflict.text
    re_saved = client.patch(url, json={"revision": 3, "checks": raw_got.json()["checks"]})
    assert re_saved.status_code == 200 and secret not in re_saved.text
    assert secret not in app.state.projects.of(str(repo)).model_dump_json()


def test_patch_agreed_scrubs_before_checks_and_handles_missing_folders_and_git_errors(
    tmp_path: Path, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, made = _session(tmp_path, client)
    app = client.app  # type: ignore[attr-defined]
    url = f"/api/sessions/{made['id']}/agreed"

    async def fake_ask(what: str, **given: Any) -> dict[str, Any]:
        if what == "checks":
            return {
                "checks": [
                    {"id": "c_pytest", "name": "pytest", "command": "pytest -q", "folder": ""},
                    {"id": "c_other", "name": "other", "command": "true", "folder": ""},
                ]
            }
        raise AssertionError(f"Unexpected engine call: {what}")

    app.state.work.checker._engine.ask = fake_ask

    # A missing record.project path is skipped instead of raising FileNotFoundError.
    record = app.state.work.record_of(made["id"])
    assert record is not None
    missing_project = str(tmp_path / "gone-project")
    record.project = missing_project
    ok = client.patch(url, json={"revision": 1, "goal": "Still works", "checks": ["c_pytest"]})
    assert ok.status_code == 200
    assert [check.id for check in app.state.projects.of(missing_project).checks] == ["c_pytest"]

    # Establish baseline checks on the real repo project.
    record.project = str(repo)
    baseline = client.patch(url, json={"revision": 2, "goal": "Baseline", "checks": ["c_pytest"]})
    assert baseline.status_code == 200
    assert [check.id for check in app.state.projects.of(str(repo)).checks] == ["c_pytest"]

    # A GitProblem during scrubbing returns 409 and leaves Project.checks unchanged.
    async def failing_git(folder: str | Path, *args: str, **more: Any) -> str | None:
        raise GitProblem("git timed out after 30s.")

    with monkeypatch.context() as mp:
        mp.setattr(work_agreed, "ask", failing_git)
        failed = client.patch(url, json={"revision": 3, "goal": "Blocked", "checks": ["c_other"]})
        assert failed.status_code == 409
        assert [check.id for check in app.state.projects.of(str(repo)).checks] == ["c_pytest"]
        assert record.agreed is not None and record.agreed.revision == 3
    assert client.get(url).json()["revision"] == 3


async def test_work_agreed_calls_nets_begin_and_loads_files_with_keys_to_scrub(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "repo")
    (repo / ".gitignore").write_text(".env\n**/local.env\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "Ignore env")

    root_secret = "sk-live-root-9988776655443322"
    rotated_long = "abc123def456ghi789jkl01234"
    rotated_short = rotated_long[:20]
    root_json_secret = "sec_rootJsonOnlyValue123456"
    nested_secret = "ghp_nestedSecretToken1234567890"
    (repo / ".env").write_text(f"API_KEY={root_secret}\nROTATED_KEY={rotated_long}\n")
    (repo / "secrets.json").write_text(json.dumps({"client_secret": root_json_secret}))

    db = Database(tmp_path / "home" / "test.db")
    await db.init()
    projects = Projects(db)
    await projects.start()

    real_nets = Nets()
    begun: list[tuple[str, tuple[str, ...]]] = []
    out_of_calls: list[str] = []
    orig_begin = real_nets.begin
    orig_out_of = real_nets.out_of

    async def spy_begin(session_id: str, *folders: str) -> None:
        begun.append((session_id, folders))
        await orig_begin(session_id, *folders)

    def spy_out_of(session_id: str, thing: Any, key: str = "") -> Any:
        out_of_calls.append(session_id)
        return orig_out_of(session_id, thing, key)

    real_nets.begin = spy_begin  # type: ignore[method-assign]
    real_nets.out_of = spy_out_of  # type: ignore[method-assign]

    class _FakeAgent(Asks):
        def __init__(self) -> None:
            self.db = db
            self.nets = real_nets
            self.broadcaster = type("B", (), {"on_event": None, "has_listeners": lambda self, sid: False})()
            self.keeper: WorkKeeper | None = None

    agent = _FakeAgent()
    keeper = WorkKeeper(agent, Engine(), projects)  # type: ignore[arg-type]
    try:
        session = await db.create_session(title="Scrub", workspace_path=str(repo), model_id="m")
        await keeper.created(session)

        called_files_with_keys: list[str] = []
        real_files_with_keys = work_agreed.files_with_keys

        async def spy_files_with_keys(root: str) -> Any:
            called_files_with_keys.append(root)
            return await real_files_with_keys(root)

        monkeypatch.setattr(work_agreed, "files_with_keys", spy_files_with_keys)

        agreed = WorkAgreed(agent, projects, keeper)  # type: ignore[arg-type]
        entry = await agreed.record_failed_try(
            session,
            summary=f"Printed {root_secret} and {root_json_secret}",
            reason=f"Auth failed for {root_secret}",
            files=["importer.py"],
            kind="check",
        )
        assert len(begun) == 1 and begun[0][0] == session.id
        assert out_of_calls
        assert called_files_with_keys
        for secret in (root_secret, root_json_secret):
            assert secret not in entry.summary and secret not in entry.reason

        # Rotate the key to a shorter prefix on disk while nets still keeps the longer secret.
        (repo / ".env").write_text(f"API_KEY={root_secret}\nROTATED_KEY={rotated_short}\n")
        sub = repo / "sub"
        sub.mkdir()
        (sub / "local.env").write_text(f"SERVICE_TOKEN={nested_secret}\n")

        # Seed secrets on record.agreed and an existing failed_tries item before record_failed_try.
        record = keeper.record_of(session.id)
        assert record is not None
        record.agreed = Agreed(
            goal=f"Preexisting {nested_secret}",
            decisions=[f"Keep {rotated_long}"],
            boundaries=[f"Hide {root_json_secret}"],
            checks=[f"check {root_secret}"],
            revision=1,
        )
        record.failed_tries.append(
            FailedTry(
                id="ft_seeded",
                at="2026-12-25T17:00:00Z",
                agent_id="codex",
                summary=f"Old {rotated_long}",
                reason=f"Token {root_json_secret}",
                files=[f"{nested_secret}.py"],
                kind="check",
            )
        )
        await agreed.record_failed_try(session, summary="Check retry", reason="failed", kind="check")
        raw_after_try = (await db.load_work())[session.id]
        for secret in (root_secret, rotated_long, rotated_long[20:], root_json_secret, nested_secret):
            assert secret not in raw_after_try

        # Seed secrets on an existing failed_tries item before patch as well.
        record.failed_tries.append(
            FailedTry(
                id="ft_before_patch",
                at="2026-12-25T17:01:00Z",
                agent_id="codex",
                summary=f"Before patch {rotated_long}",
                reason=f"Net only {root_json_secret}",
                files=["a.py"],
                kind="check",
            )
        )
        patched = await agreed.patch(
            session,
            work_agreed.AgreedPatch(
                revision=1,
                goal=f"Rotate {rotated_long} and {nested_secret}",
                decisions=[f"Never log {root_json_secret}"],
                boundaries=[f"Do not expose {root_secret}"],
            ),
        )
        assert len(called_files_with_keys) >= 2
        raw_saved = (await db.load_work())[session.id]
        for secret in (root_secret, rotated_long, rotated_long[20:], root_json_secret, nested_secret):
            assert secret not in raw_saved
            assert secret not in patched.model_dump_json()

        # Verify cap at 50 when recording many tries.
        for idx in range(FAILED_TRIES_LIMIT + 5):
            await agreed.record_failed_try(session, summary=f"Attempt {idx}", entry_id=f"e{idx}")
        persisted = json.loads((await db.load_work())[session.id])
        assert len(persisted["failed_tries"]) == FAILED_TRIES_LIMIT
        assert persisted["failed_tries"][0]["id"] == "e5"
        assert persisted["failed_tries"][-1]["id"] == f"e{FAILED_TRIES_LIMIT + 4}"
        assert agreed._locks == {}
    finally:
        await keeper.close()


async def test_work_agreed_handles_record_rotation_deletion_and_save_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "repo")
    db = Database(tmp_path / "home" / "test.db")
    await db.init()
    projects = Projects(db)
    await projects.start()

    class _FakeAgent(Asks):
        def __init__(self) -> None:
            self.db = db
            self.nets = Nets()
            self.broadcaster = type("B", (), {"on_event": None, "has_listeners": lambda self, sid: False})()
            self.keeper: WorkKeeper | None = None

    agent = _FakeAgent()
    keeper = WorkKeeper(agent, Engine(), projects)  # type: ignore[arg-type]
    try:
        session = await db.create_session(title="Races", workspace_path=str(repo), model_id="m")
        await keeper.created(session)
        agreed = WorkAgreed(agent, projects, keeper)  # type: ignore[arg-type]

        # Replacing the WorkRecord mid-await must not lose edits or failed tries.
        real_files_with_keys = work_agreed.files_with_keys
        rotated: list[WorkRecord] = []

        async def rotate_once(root: str) -> Any:
            if not rotated:
                fresh = WorkRecord(folder=str(repo), project=str(repo))
                keeper._records[session.id] = fresh
                rotated.append(fresh)
            return await real_files_with_keys(root)

        monkeypatch.setattr(work_agreed, "files_with_keys", rotate_once)
        saved = await agreed.patch(session, work_agreed.AgreedPatch(revision=1, goal="After rotation"))
        assert len(rotated) == 1
        assert saved.goal == "After rotation" and saved.revision == 2
        assert keeper.record_of(session.id) is rotated[0]
        assert json.loads((await db.load_work())[session.id])["agreed"]["goal"] == "After rotation"

        rotated.clear()
        await agreed.record_failed_try(session, summary="After second rotation", entry_id="ft_rot")
        assert len(rotated) == 1
        assert [item.id for item in rotated[0].failed_tries] == ["ft_rot"]
        assert [item["id"] for item in json.loads((await db.load_work())[session.id])["failed_tries"]] == ["ft_rot"]

        # Save failures roll back in-memory mutations.
        live_record = keeper.record_of(session.id)
        assert live_record is not None
        prev_agreed = live_record.agreed
        prev_tries = list(live_record.failed_tries)
        # Save failure leaves in-memory state unchanged.
        orig_save = db.save_work

        async def broken_save(sid: str, data: str) -> None:
            raise sqlite3.OperationalError("disk full")

        monkeypatch.setattr(db, "save_work", broken_save)
        monkeypatch.setattr(work_agreed, "files_with_keys", real_files_with_keys)
        with pytest.raises(sqlite3.OperationalError):
            await agreed.patch(session, work_agreed.AgreedPatch(revision=1, goal="Unsaved"))
        assert live_record.agreed == prev_agreed
        assert live_record.failed_tries == prev_tries
        with pytest.raises(sqlite3.OperationalError):
            await agreed.record_failed_try(session, summary="Unsaved try", entry_id="ft_bad")
        assert live_record.agreed == prev_agreed
        assert live_record.failed_tries == prev_tries
        assert agreed._locks == {}
        monkeypatch.setattr(db, "save_work", orig_save)

        # Concurrent operations serialize on one lock and clean it up when both finish.
        entered = asyncio.Event()
        release = asyncio.Event()

        async def slow_files(root: str) -> Any:
            entered.set()
            await release.wait()
            return await real_files_with_keys(root)

        monkeypatch.setattr(work_agreed, "files_with_keys", slow_files)
        first = asyncio.create_task(agreed.record_failed_try(session, summary="First", entry_id="ft_c1"))
        await entered.wait()
        second = asyncio.create_task(agreed.record_failed_try(session, summary="Second", entry_id="ft_c2"))
        await asyncio.sleep(0)
        assert session.id in agreed._locks and agreed._locks[session.id][1] == 2
        release.set()
        await asyncio.gather(first, second)
        assert agreed._locks == {}

        # Deleting the session before or mid-await raises AgreedMissing and never resurrects it.
        monkeypatch.setattr(work_agreed, "files_with_keys", real_files_with_keys)

        async def delete_mid_await(root: str) -> Any:
            await db.delete_session(session.id)
            keeper.forget(session.id)
            return await real_files_with_keys(root)

        monkeypatch.setattr(work_agreed, "files_with_keys", delete_mid_await)
        with pytest.raises(AgreedMissing):
            await agreed.patch(session, work_agreed.AgreedPatch(revision=1, goal="Ghost"))
        assert keeper.record_of(session.id) is None

        monkeypatch.setattr(work_agreed, "files_with_keys", real_files_with_keys)
        with pytest.raises(AgreedMissing):
            await agreed.patch(session, work_agreed.AgreedPatch(revision=1, goal="Ghost again"))
        assert keeper.record_of(session.id) is None
        assert agreed._locks == {}
    finally:
        await keeper.close()


async def test_patch_agreed_keeps_project_checks_unchanged_on_failure_or_conflict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "repo")
    db = Database(tmp_path / "home" / "test.db")
    await db.init()
    projects = Projects(db)
    await projects.start()

    class _FakeAgent(Asks):
        def __init__(self) -> None:
            self.db = db
            self.nets = Nets()
            self.broadcaster = type("B", (), {"on_event": None, "has_listeners": lambda self, sid: False})()
            self.keeper: WorkKeeper | None = None

    agent = _FakeAgent()
    engine = Engine()
    keeper = WorkKeeper(agent, engine, projects)  # type: ignore[arg-type]
    try:
        session = await db.create_session(title="Checks rollback", workspace_path=str(repo), model_id="m")
        await keeper.created(session)
        agreed = WorkAgreed(agent, projects, keeper)  # type: ignore[arg-type]

        baseline = ChosenCheck(id="c_base", name="base", command="true")
        await projects.change(str(repo), checks=[baseline.model_dump()])
        told_projects: list[str] = []
        monkeypatch.setattr(keeper, "tell_project", told_projects.append)

        async def listed_ask(what: str, **given: Any) -> dict[str, Any]:
            if what == "checks":
                return {
                    "checks": [
                        {"id": "c_base", "name": "base", "command": "true", "folder": ""},
                        {"id": "c_other", "name": "other", "command": "true", "folder": ""},
                    ]
                }
            raise AssertionError(f"Unexpected engine call: {what}")

        engine.ask = listed_ask  # type: ignore[method-assign]
        record = keeper.record_of(session.id)
        assert record is not None
        record.agreed = Agreed(goal="Before", checks=["base"], revision=1)
        record.failed_tries = [FailedTry(id="ft0", at="2026-12-25T17:00:00Z", summary="Before try")]
        await keeper.save(session.id)
        prev_agreed = record.agreed
        prev_tries = list(record.failed_tries)

        # Save failure leaves Project.checks untouched and keeps record state unchanged.
        orig_save = db.save_work

        async def broken_save(sid: str, data: str) -> None:
            raise sqlite3.OperationalError("disk full")

        monkeypatch.setattr(db, "save_work", broken_save)
        with pytest.raises(sqlite3.OperationalError):
            await agreed.patch(session, work_agreed.AgreedPatch(revision=1, goal="After", checks=["c_other"]))
        assert projects.of(str(repo)).checks == [baseline]
        assert record.agreed == prev_agreed and record.failed_tries == prev_tries
        assert told_projects == []
        monkeypatch.setattr(db, "save_work", orig_save)

        # Project persistence failure leaves Projects in-memory state and record state unchanged.
        orig_save_project = db.save_project

        async def broken_save_project(path: str, data: str) -> None:
            raise sqlite3.OperationalError("project disk full")

        monkeypatch.setattr(db, "save_project", broken_save_project)
        with pytest.raises(sqlite3.OperationalError):
            await agreed.patch(session, work_agreed.AgreedPatch(revision=1, goal="After", checks=["c_other"]))
        assert projects.of(str(repo)).checks == [baseline]
        assert (await agreed.get(session)).checks == ["base"]
        assert record.agreed == prev_agreed and record.failed_tries == prev_tries
        persisted = WorkRecord.model_validate_json((await db.load_work())[session.id])
        assert persisted.agreed == prev_agreed and persisted.failed_tries == prev_tries
        assert told_projects == []
        monkeypatch.setattr(db, "save_project", orig_save_project)

        # Revision conflict during resolve_in leaves Project.checks untouched.
        calls = 0

        async def bump_during_resolve(what: str, **given: Any) -> dict[str, Any]:
            nonlocal calls
            calls += 1
            if calls == 2:
                record.agreed = Agreed(goal="Concurrent", checks=["base"], revision=2)
            return await listed_ask(what, **given)

        engine.ask = bump_during_resolve  # type: ignore[method-assign]
        with pytest.raises(AgreedConflict):
            await agreed.patch(session, work_agreed.AgreedPatch(revision=1, goal="Stale", checks=["c_other"]))
        assert projects.of(str(repo)).checks == [baseline]
        assert told_projects == []

        # Session deletion during resolve_in leaves Project.checks untouched.
        calls = 0

        async def delete_during_resolve(what: str, **given: Any) -> dict[str, Any]:
            nonlocal calls
            calls += 1
            if calls == 2:
                await db.delete_session(session.id)
                keeper.forget(session.id)
            return await listed_ask(what, **given)

        engine.ask = delete_during_resolve  # type: ignore[method-assign]
        with pytest.raises(AgreedMissing):
            await agreed.patch(session, work_agreed.AgreedPatch(revision=2, goal="Ghost", checks=["c_other"]))
        assert projects.of(str(repo)).checks == [baseline]
        assert told_projects == []
    finally:
        await keeper.close()


async def test_scrubber_finds_non_env_secrets_in_copy_of_and_new_subdirs(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    (repo / ".gitignore").write_text(".env\n**/local.env\nsecrets.json\n**/secrets.json\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "Ignore secrets")
    main_secret = "sec_onlyInMainRepo123456"
    sub_env_secret = "sub_env_secret_12345678"
    sub_json_secret = "sec_subDirOnly1234567890"
    (repo / "secrets.json").write_text(json.dumps({"client_secret": main_secret}))

    copy = tmp_path / "copy"
    git(repo, "worktree", "add", "-q", "-b", "copy", str(copy))
    assert not (copy / "secrets.json").exists()

    db = Database(tmp_path / "home" / "test.db")
    await db.init()
    projects = Projects(db)
    await projects.start()
    real_nets = Nets()

    class _FakeAgent(Asks):
        def __init__(self) -> None:
            self.db = db
            self.nets = real_nets
            self.broadcaster = type("B", (), {"on_event": None, "has_listeners": lambda self, sid: False})()
            self.keeper: WorkKeeper | None = None

    agent = _FakeAgent()
    keeper = WorkKeeper(agent, Engine(), projects)  # type: ignore[arg-type]
    try:
        session = await db.create_session(title="Copy", workspace_path=str(copy), copy_of=str(repo), model_id="m")
        await keeper.created(session)
        # Simulate a net that was initialized with only the copy folder.
        await real_nets.begin(session.id, str(copy))

        agreed = WorkAgreed(agent, projects, keeper)  # type: ignore[arg-type]
        patched = await agreed.patch(
            session,
            work_agreed.AgreedPatch(revision=1, goal=f"Keep {main_secret}"),
        )
        entry = await agreed.record_failed_try(session, summary=f"Saw {main_secret}", kind="check")
        raw_work = (await db.load_work())[session.id]
        assert main_secret not in patched.model_dump_json()
        assert main_secret not in entry.summary
        assert main_secret not in raw_work

        # Add a subdirectory with both .env and secrets.json after nets.begin ran.
        sub = repo / "sub"
        sub.mkdir()
        (sub / "local.env").write_text(f"SERVICE_TOKEN={sub_env_secret}\n")
        (sub / "secrets.json").write_text(json.dumps({"client_secret": sub_json_secret}))

        patched2 = await agreed.patch(
            session,
            work_agreed.AgreedPatch(revision=2, goal=f"Avoid {sub_env_secret} and {sub_json_secret}"),
        )
        entry2 = await agreed.record_failed_try(
            session, summary=f"Printed {sub_env_secret} and {sub_json_secret}", kind="check"
        )
        raw_work2 = (await db.load_work())[session.id]
        for secret in (main_secret, sub_env_secret, sub_json_secret):
            assert secret not in patched2.model_dump_json()
            assert secret not in entry2.summary
            assert secret not in raw_work2

        # WorkChecker._round initializes nets with both workspace_path and copy_of.
        fresh_session = await db.create_session(title="Round", workspace_path=str(copy), copy_of=str(repo), model_id="m")
        round_begun: list[tuple[str, tuple[str, ...]]] = []
        orig_begin = real_nets.begin

        async def spy_begin(sid: str, *folders: str) -> None:
            round_begun.append((sid, folders))
            await orig_begin(sid, *folders)

        real_nets.begin = spy_begin  # type: ignore[method-assign]
        await keeper.checker._round(fresh_session, Checking(checks=[]))
        assert round_begun == [(fresh_session.id, (str(copy), str(repo)))]
    finally:
        await keeper.close()


async def test_ensure_record_preserves_concurrent_work_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "repo")
    db = Database(tmp_path / "home" / "test.db")
    await db.init()
    projects = Projects(db)
    await projects.start()

    class _FakeAgent(Asks):
        def __init__(self) -> None:
            self.db = db
            self.nets = Nets()
            self.broadcaster = type("B", (), {"on_event": None, "has_listeners": lambda self, sid: False})()
            self.keeper: WorkKeeper | None = None

    agent = _FakeAgent()
    keeper = WorkKeeper(agent, Engine(), projects)  # type: ignore[arg-type]
    try:
        session = await db.create_session(title="Legacy", workspace_path=str(repo), model_id="m")
        assert keeper.record_of(session.id) is None
        concurrent = WorkRecord(
            folder=str(repo),
            project=str(repo),
            start="abc123",
            root=str(repo),
            touched=["a.txt"],
        )

        async def insert_concurrent(path: str) -> str:
            keeper._records[session.id] = concurrent
            return str(repo)

        monkeypatch.setattr(work_agreed, "project_of", insert_concurrent)
        agreed = WorkAgreed(agent, projects, keeper)  # type: ignore[arg-type]
        saved = await agreed.patch(session, work_agreed.AgreedPatch(revision=1, goal="Keep record"))
        assert keeper.record_of(session.id) is concurrent
        assert concurrent.start == "abc123"
        assert concurrent.root == str(repo)
        assert concurrent.touched == ["a.txt"]
        assert saved.goal == "Keep record" and saved.revision == 2
    finally:
        await keeper.close()


def test_agent_caller_gets_403_and_unauthenticated_gets_401(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    for client in _make_client(tmp_path, callers=_StubCallers(None)):
        made = client.post("/api/sessions", json={"workspace_path": str(repo), "model_id": "m"}).json()
        session_id = made["id"]

        assert client.get(f"/api/sessions/{session_id}/agreed", headers={"Authorization": ""}).status_code == 401
        assert client.patch(f"/api/sessions/{session_id}/agreed", headers={"Authorization": ""}, json={"revision": 1}).status_code == 401
        assert client.patch("/api/project", headers={"Authorization": ""}, params={"path": str(repo)}, json={"rounds": 1}).status_code == 401

    for agent_client in _make_client(tmp_path, callers=_StubCallers(FROM_AN_AGENT)):
        got = agent_client.get(f"/api/sessions/{session_id}/agreed")
        assert got.status_code == 403 and got.json()["detail"] == FROM_AN_AGENT
        patched = agent_client.patch(f"/api/sessions/{session_id}/agreed", json={"revision": 1, "goal": "x"})
        assert patched.status_code == 403 and patched.json()["detail"] == FROM_AN_AGENT
        proj = agent_client.patch("/api/project", params={"path": str(repo)}, json={"rounds": 0})
        assert proj.status_code == 403 and proj.json()["detail"] == FROM_AN_AGENT


def test_agreed_route_persists_across_restart(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    for client in _make_client(tmp_path):
        made = client.post("/api/sessions", json={"workspace_path": str(repo), "model_id": "m"}).json()
        sid = made["id"]
        saved = client.patch(
            f"/api/sessions/{sid}/agreed",
            json={"revision": 1, "goal": "Persist goal", "decisions": ["D1"], "boundaries": ["B1"]},
        )
        assert saved.status_code == 200
        assert client.patch("/api/project", params={"path": str(repo)}, json={"rounds": 1}).status_code == 200

    for client in _make_client(tmp_path):
        got = client.get(f"/api/sessions/{sid}/agreed")
        assert got.status_code == 200
        assert got.json()["goal"] == "Persist goal"
        assert got.json()["decisions"] == ["D1"]
        assert got.json()["boundaries"] == ["B1"]
        assert got.json()["revision"] == 2
        assert client.get("/api/project", params={"path": str(repo)}).json()["rounds"] == 1


def test_ambiguous_raw_and_colliding_scrubbed_check_names(tmp_path: Path, client: TestClient) -> None:
    repo, made = _session(tmp_path, client)
    secret = "sk-live-check-998877665544"
    (repo / ".gitignore").write_text(".env\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "Ignore env")
    (repo / ".env").write_text(f"API_KEY={secret}\n")

    app = client.app  # type: ignore[attr-defined]
    listed: list[dict[str, Any]] = [
        {"id": "c_raw_1", "name": f"lint {secret}", "command": "true", "folder": ""},
        {"id": "c_raw_2", "name": f"lint {secret}", "command": "true", "folder": "sub"},
    ]

    async def fake_ask(what: str, **given: Any) -> dict[str, Any]:
        if what == "checks":
            return {"checks": list(listed)}
        raise AssertionError(f"Unexpected engine call: {what}")

    app.state.work.checker._engine.ask = fake_ask
    url = f"/api/sessions/{made['id']}/agreed"

    ambiguous_raw = client.patch(url, json={"revision": 1, "checks": [f"lint {secret}"]})
    assert ambiguous_raw.status_code == 409
    assert secret not in ambiguous_raw.text
    assert "(hidden: API_KEY)" in ambiguous_raw.json()["detail"]
    assert client.get(url).json()["revision"] == 1

    # Literal scrubbed-looking name colliding with a raw secret check name must be ambiguous.
    listed[:] = [
        {"id": "c_lit", "name": "lint (hidden: API_KEY)", "command": "true", "folder": ""},
        {"id": "c_raw", "name": f"lint {secret}", "command": "true", "folder": "sub"},
    ]
    colliding = client.patch(url, json={"revision": 1, "checks": ["lint (hidden: API_KEY)"]})
    assert colliding.status_code == 409
    assert secret not in colliding.text
    assert client.get(url).json()["revision"] == 1

    by_id = client.patch(url, json={"revision": 1, "checks": ["c_raw"]})
    assert by_id.status_code == 200
    assert secret not in by_id.text
    assert [check.id for check in app.state.projects.of(str(repo)).checks] == ["c_raw"]


async def test_scrubber_finds_non_env_secrets_in_dirs_without_env(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    (repo / ".gitignore").write_text("config/secrets.json\nprivate_cfg/\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "Ignore secret files")

    cfg_dir = repo / "config"
    cfg_dir.mkdir()
    cfg_secret = "sec_configDirOnly12345678"
    (cfg_dir / "secrets.json").write_text(json.dumps({"client_secret": cfg_secret}))

    priv_dir = repo / "private_cfg"
    priv_dir.mkdir()
    priv_secret = "sec_ignoredDirOnly1234567"
    (priv_dir / "secrets.json").write_text(json.dumps({"client_secret": priv_secret}))

    plain = tmp_path / "plain"
    plain_cfg = plain / "config"
    plain_cfg.mkdir(parents=True)
    plain_secret = "sec_plainFolderOnly123456"
    (plain_cfg / "secrets.json").write_text(json.dumps({"client_secret": plain_secret}))

    db = Database(tmp_path / "home" / "test.db")
    await db.init()
    projects = Projects(db)
    await projects.start()

    class _FakeAgent(Asks):
        def __init__(self) -> None:
            self.db = db
            self.nets = Nets()
            self.broadcaster = type("B", (), {"on_event": None, "has_listeners": lambda self, sid: False})()
            self.keeper: WorkKeeper | None = None

    agent = _FakeAgent()
    keeper = WorkKeeper(agent, Engine(), projects)  # type: ignore[arg-type]
    try:
        git_session = await db.create_session(title="Git", workspace_path=str(repo), model_id="m")
        plain_session = await db.create_session(title="Plain", workspace_path=str(plain), model_id="m")
        await keeper.created(git_session)
        await keeper.created(plain_session)
        agreed = WorkAgreed(agent, projects, keeper)  # type: ignore[arg-type]

        patched = await agreed.patch(
            git_session,
            work_agreed.AgreedPatch(revision=1, goal=f"Fix {cfg_secret} and {priv_secret}"),
        )
        entry = await agreed.record_failed_try(
            git_session,
            summary=f"Saw {cfg_secret} and {priv_secret}",
            kind="check",
        )
        raw_git = (await db.load_work())[git_session.id]
        for secret in (cfg_secret, priv_secret):
            assert secret not in patched.model_dump_json()
            assert secret not in entry.summary
            assert secret not in raw_git

        plain_patched = await agreed.patch(
            plain_session,
            work_agreed.AgreedPatch(revision=1, goal=f"Fix {plain_secret}"),
        )
        raw_plain = (await db.load_work())[plain_session.id]
        assert plain_secret not in plain_patched.model_dump_json()
        assert plain_secret not in raw_plain
    finally:
        await keeper.close()


async def test_agreed_get_waits_for_commit_cancel_reconciles_and_delete_before_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "repo")
    db = Database(tmp_path / "home" / "test.db")
    await db.init()
    projects = Projects(db)
    await projects.start()

    class _FakeAgent(Asks):
        def __init__(self) -> None:
            self.db = db
            self.nets = Nets()
            self.broadcaster = type("B", (), {"on_event": None, "has_listeners": lambda self, sid: False})()
            self.keeper: WorkKeeper | None = None

    agent = _FakeAgent()
    engine = Engine()
    keeper = WorkKeeper(agent, engine, projects)  # type: ignore[arg-type]
    try:
        session = await db.create_session(title="Consistency", workspace_path=str(repo), model_id="m")
        await keeper.created(session)
        agreed = WorkAgreed(agent, projects, keeper)  # type: ignore[arg-type]

        baseline = ChosenCheck(id="c_base", name="base", command="true")
        other = ChosenCheck(id="c_other", name="other", command="true")
        await projects.change(str(repo), checks=[baseline.model_dump()])

        async def listed_ask(what: str, **given: Any) -> dict[str, Any]:
            if what == "checks":
                return {
                    "checks": [
                        {"id": "c_base", "name": "base", "command": "true", "folder": ""},
                        {"id": "c_other", "name": "other", "command": "true", "folder": ""},
                    ]
                }
            raise AssertionError(f"Unexpected engine call: {what}")

        engine.ask = listed_ask  # type: ignore[method-assign]
        record = keeper.record_of(session.id)
        assert record is not None
        record.agreed = Agreed(goal="Before", checks=["base"], revision=1)
        await keeper.save(session.id)

        # (a) Concurrent get waits on _session_lock and never observes uncommitted state.
        entered = asyncio.Event()
        release = asyncio.Event()
        orig_save_project = db.save_project

        async def paused_save_project(path: str, data: str) -> None:
            entered.set()
            await release.wait()
            await orig_save_project(path, data)

        monkeypatch.setattr(db, "save_project", paused_save_project)
        writer = asyncio.create_task(
            agreed.patch(session, work_agreed.AgreedPatch(revision=1, goal="After", checks=["c_other"]))
        )
        await entered.wait()
        assert record.agreed.revision == 1 and record.agreed.goal == "Before"
        reader = asyncio.create_task(agreed.get(session))
        await asyncio.sleep(0)
        assert not reader.done()
        release.set()
        await writer
        seen = await reader
        assert seen.revision == 2 and seen.goal == "After" and seen.checks == ["other"]

        # (b) Cancelling during save_project before commit rolls back SQLite and keeps memory consistent.
        entered = asyncio.Event()
        release = asyncio.Event()

        async def block_save_project(path: str, data: str) -> None:
            entered.set()
            await release.wait()

        monkeypatch.setattr(db, "save_project", block_save_project)
        cancelled_before = asyncio.create_task(
            agreed.patch(session, work_agreed.AgreedPatch(revision=2, goal="Cancelled", checks=["c_base"]))
        )
        await entered.wait()
        cancelled_before.cancel()
        with pytest.raises(asyncio.CancelledError):
            await cancelled_before
        monkeypatch.setattr(db, "save_project", orig_save_project)
        assert record.agreed.revision == 2 and record.agreed.goal == "After"
        assert projects.of(str(repo)).checks == [other]
        persisted_after_cancel = WorkRecord.model_validate_json((await db.load_work())[session.id])
        assert persisted_after_cancel.agreed is not None
        assert persisted_after_cancel.agreed.revision == 2 and persisted_after_cancel.agreed.goal == "After"

        # (c) Cancelling after save_project commits leaves memory and SQLite aligned at the new state.
        async def commit_then_cancel(path: str, data: str) -> None:
            await orig_save_project(path, data)
            raise asyncio.CancelledError()

        monkeypatch.setattr(db, "save_project", commit_then_cancel)
        cancelled_after = asyncio.create_task(
            agreed.patch(session, work_agreed.AgreedPatch(revision=2, goal="Committed", checks=["c_base"]))
        )
        with pytest.raises(asyncio.CancelledError):
            await cancelled_after
        monkeypatch.setattr(db, "save_project", orig_save_project)
        assert record.agreed.revision == 3 and record.agreed.goal == "Committed"
        assert projects.of(str(repo)).checks == [baseline]
        persisted_committed = WorkRecord.model_validate_json((await db.load_work())[session.id])
        assert persisted_committed.agreed is not None
        assert persisted_committed.agreed.revision == 3 and persisted_committed.agreed.goal == "Committed"

        # (d) Deleting session right before db.save_work raises AgreedMissing without changing Project.checks.
        orig_save_work = db.save_work

        async def delete_then_save_work(sid: str, data: str) -> None:
            await db.delete_session(sid)
            await orig_save_work(sid, data)

        monkeypatch.setattr(db, "save_work", delete_then_save_work)
        with pytest.raises(AgreedMissing):
            await agreed.patch(session, work_agreed.AgreedPatch(revision=3, goal="Ghost", checks=["c_other"]))
        assert projects.of(str(repo)).checks == [baseline]
        monkeypatch.setattr(db, "save_work", orig_save_work)

        # (e) Deleting session during get's scrubber raises AgreedMissing.
        live2 = await db.create_session(title="Get delete", workspace_path=str(repo), model_id="m")
        await keeper.created(live2)
        real_files = work_agreed.files_with_keys

        async def delete_on_get(root: str) -> Any:
            await db.delete_session(live2.id)
            return await real_files(root)

        monkeypatch.setattr(work_agreed, "files_with_keys", delete_on_get)
        with pytest.raises(AgreedMissing):
            await agreed.get(live2)
        monkeypatch.setattr(work_agreed, "files_with_keys", real_files)
    finally:
        await keeper.close()


async def test_missing_copy_of_skipped_by_checker_and_scrubber(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    copy = tmp_path / "copy"
    git(repo, "worktree", "add", "-q", "-b", "copy", str(copy))
    gone = tmp_path / "gone-repo"

    db = Database(tmp_path / "home" / "test.db")
    await db.init()
    projects = Projects(db)
    await projects.start()
    real_nets = Nets()
    begun: list[tuple[str, tuple[str, ...]]] = []
    orig_begin = real_nets.begin

    async def spy_begin(sid: str, *folders: str) -> None:
        begun.append((sid, folders))
        await orig_begin(sid, *folders)

    real_nets.begin = spy_begin  # type: ignore[method-assign]

    class _FakeAgent(Asks):
        def __init__(self) -> None:
            self.db = db
            self.nets = real_nets
            self.broadcaster = type("B", (), {"on_event": None, "has_listeners": lambda self, sid: False})()
            self.keeper: WorkKeeper | None = None

    agent = _FakeAgent()
    engine = Engine()
    engine.ask = AsyncMock(return_value={"check": "c1", "name": "ok", "state": "passed"})  # type: ignore[method-assign]
    keeper = WorkKeeper(agent, engine, projects)  # type: ignore[arg-type]
    try:
        session = await db.create_session(title="Moved", workspace_path=str(copy), copy_of=str(gone), model_id="m")
        await keeper.checker._round(session, Checking(checks=[ChosenCheck(id="c1", name="ok", command="true")]))
        assert begun == [(session.id, (str(copy),))]
        engine.ask.assert_awaited_once()

        missing = await db.create_session(title="Gone", workspace_path=str(gone), model_id="m")
        agreed = WorkAgreed(agent, projects, keeper)  # type: ignore[arg-type]
        begun.clear()
        await agreed._scrubber(missing)
        assert begun == []
        assert not real_nets.knows(missing.id)
    finally:
        await keeper.close()
