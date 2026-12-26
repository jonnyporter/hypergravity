"""Tests for dictionary routes and the single decisions queue."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
# Import main before test helpers that touch git_work to avoid the git_work/agents import cycle.
from hypergravity_server.main import create_app

from office import git, make_repo, own_surroundings  # noqa: F401
from phone import DoorPhone, Keys
from test_channel import free_socket

from hypergravity_server import words
from hypergravity_server.config import ServerConfig, decode_key, load_or_create_config
from hypergravity_server.db import Database, utc_now
from hypergravity_server.files.asked import _Pending
from hypergravity_server.lmstudio import LMStudioClient
from hypergravity_server.models import ApprovalRequest, UserQuestion, WorkAsks
from hypergravity_server.rights import route_scopes
from hypergravity_server.speaking_api import _extract_identifiers
from hypergravity_server.work import Facts, Landed, WorkRecord
from hypergravity_server.work_clashes import ClashPlace, ClashPlaces

KEY = "test-key-of-some-length"
SHORT_ENV_SECRET = "winter2026"
SUB_ENV_SECRET = "summer999"


def _make_app(tmp_path: Path, *, db_path: Path | None = None, listener: Any = None) -> Any:
    cfg = load_or_create_config() if listener is not None else ServerConfig(token=KEY, default_workspace=str(tmp_path))
    cfg.default_workspace = str(tmp_path)
    return main_app(cfg, db_path or (tmp_path / "home" / "test.db"), listener)


def main_app(cfg: ServerConfig, db_path: Path, listener: Any) -> Any:
    return create_app(
        config=cfg,
        db=Database(db_path),
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        enable_mdns=False,
        enable_wormhole=False,
        network=listener,
    )


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(_make_app(tmp_path), client=("127.0.0.1", 50000)) as test_client:
        test_client.headers["Authorization"] = f"Bearer {KEY}"
        yield test_client


def _make_session(client: TestClient, workspace: Path, title: str = "Rate limits") -> str:
    resp = client.post("/api/sessions", json={"title": title, "workspace_path": str(workspace)})
    assert resp.status_code == 200
    return str(resp.json()["id"])


def _approval(
    sid: str,
    aid: str,
    *,
    tool: str = "run_command",
    command: str | None = None,
    sandboxed: bool | None = True,
    diff_preview: str | None = None,
    arguments: dict[str, Any] | None = None,
    summary: str = "",
) -> ApprovalRequest:
    args = arguments if arguments is not None else ({"command": command} if command is not None else {})
    return ApprovalRequest(
        id=aid,
        session_id=sid,
        tool_call_id=f"tc-{aid}",
        tool_name=tool,
        summary=summary,
        arguments_json=json.dumps(args),
        diff_preview=diff_preview,
        command=command,
        sandboxed=sandboxed,
        created_at=utc_now(),
    )


async def _register_approval(app: Any, approval: ApprovalRequest) -> asyncio.Future[str]:
    await app.state.db.create_approval(approval)
    fut = app.state.agent.approvals.register(approval, run_id=f"run-{approval.id}")
    await app.state.work._note_approval(approval.session_id, approval)
    return fut


async def _register_question(app: Any, question: UserQuestion) -> asyncio.Future[str]:
    await app.state.db.create_question(question)
    fut = app.state.agent.questions.register(question, run_id=f"run-{question.id}")
    await app.state.work._note_question(question.session_id, question.model_dump())
    return fut


def _register_secret(app: Any, sid: str, secret_id: str, name: str = "STRIPE_KEY") -> asyncio.Future[str]:
    fut: asyncio.Future[str] = asyncio.get_running_loop().create_future()
    pending = _Pending(session_id=sid, name=name, waiters=[fut], card={"id": secret_id, "name": name}, id=secret_id)
    app.state.asked._cards[secret_id] = pending
    app.state.work.live(sid).asking[secret_id] = (
        WorkAsks(kind="secret", id=secret_id),
        words.wants_a_key(name),
        False,
    )
    return fut


async def _cleanup_futures(futures: list[asyncio.Future[str]]) -> None:
    for fut in futures:
        if not fut.done():
            fut.cancel()
    await asyncio.sleep(0)


def test_route_scopes_and_phone_project_guard(tmp_path: Path) -> None:
    known_repo = make_repo(tmp_path / "known")
    unknown_repo = make_repo(tmp_path / "unknown")
    non_git_known = tmp_path / "plain-known"
    sub_known = non_git_known / "sub"
    sub_known.mkdir(parents=True)
    (non_git_known / "index.ts").write_text("export function helloWorld() {}\n")

    listener = free_socket()
    port = listener.getsockname()[1]
    app = _make_app(tmp_path, listener=listener)

    expected_paths = {
        "/api/sessions/{session_id}/dictionary",
        "/api/projects/dictionary",
        "/api/decisions",
    }
    found = {route.path: route_scopes(route) for route in app.routes if getattr(route, "path", None) in expected_paths}
    assert found == {path: ["look"] for path in expected_paths}

    async def run() -> None:
        async with app.router.lifespan_context(app):
            db = app.state.db
            s_git = await db.create_session(title="Known git", workspace_path=str(known_repo), model_id="default")
            await db.create_session(title="Known plain", workspace_path=str(non_git_known), model_id="default")
            book = app.state.devices
            phone = await DoorPhone.connect(
                Keys(decode_key(book.public_key), decode_key(book.invite(rights="look"))),
                port,
            )
            try:
                ok_sess = await phone.get(f"/api/sessions/{s_git.id}/dictionary")
                assert ok_sess.status == 200
                ok_proj = await phone.get(f"/api/projects/dictionary?path={known_repo}")
                assert ok_proj.status == 200
                bad_proj = await phone.get(f"/api/projects/dictionary?path={unknown_repo}")
                assert bad_proj.status == 403
                assert bad_proj.json() == {"detail": words.NO_KNOWN_PROJECT}
                bad_sub = await phone.get(f"/api/projects/dictionary?path={sub_known}")
                assert bad_sub.status == 403
                assert bad_sub.json() == {"detail": words.NO_KNOWN_PROJECT}
                ok_dec = await phone.get("/api/decisions")
                assert ok_dec.status == 200
                assert ok_dec.json() == {"count": 0, "estimated_seconds": 0, "items": []}
            finally:
                await phone.leave()

    asyncio.run(run())


def test_dictionary_skips_secrets_examples_and_scrubs_after_restart(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "app")
    outside = tmp_path / "outside.txt"
    outside.write_text("export function leakedOutsideSymbol() {}\n")
    git(repo, "checkout", "-qb", "hyg/checkout-fix")
    (repo / "components").mkdir()
    (repo / "components" / "Checkout.tsx").write_text(
        f'import {{ useEffect }} from "react";\nexport function applyDiscount() {{ return "{SHORT_ENV_SECRET}"; }}\n'
    )
    (repo / "useCart.ts").write_text(f'export const tag = "{SUB_ENV_SECRET}";\nexport function syncCart() {{}}\n')
    (repo / "outside_link.ts").symlink_to(outside)
    (repo / ".env").write_text(f"DB_PASSWORD={SHORT_ENV_SECRET}\n")
    (repo / "services" / "api").mkdir(parents=True)
    (repo / "services" / "api" / ".env.local").write_text(f"API_KEY={SUB_ENV_SECRET}\n")
    (repo / f"{SHORT_ENV_SECRET}_helper.ts").write_text("export function hiddenFileFn() {}\n")
    (repo / ".env.example").write_text("EXAMPLE_TOKEN=demoExample99\n")
    (repo / ".env.local.sample").write_text("SAMPLE_SECRET=demoSample99\n")
    (repo / "app.env.template").write_text("TEMPLATE_KEY=demoTemplate99\n")
    (repo / ".env.dist").write_text("DIST_TOKEN=demoDist99\n")
    (repo / ".env.defaults").write_text("DEFAULTS_TOKEN=demoDefaults99\n")
    (repo / ".env.schema").write_text("SCHEMA_TOKEN=demoSchema99\n")
    (repo / "id_rsa").write_text("RSA_SECRET_MATERIAL\n")
    (repo / "credentials.json").write_text('{"api_key": "credSecretVal99"}\n')
    (repo / "server.pem").write_text("-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----\n")

    with TestClient(_make_app(tmp_path), client=("127.0.0.1", 50000)) as client:
        client.headers["Authorization"] = f"Bearer {KEY}"
        sid = _make_session(client, repo, "Checkout")
        app: Any = client.app
        # Confirm agent.nets has not initialized this session yet, matching state right after a restart.
        assert not app.state.agent.nets.knows(sid)
        main_thread = threading.get_ident()
        orig_out_of = app.state.agent.nets.out_of
        worker_net_calls: list[int] = []

        def tracked_out_of(*args: Any, **kwargs: Any) -> Any:
            if threading.get_ident() != main_thread:
                worker_net_calls.append(threading.get_ident())
            return orig_out_of(*args, **kwargs)

        app.state.agent.nets.out_of = tracked_out_of
        try:
            resp = client.get(f"/api/sessions/{sid}/dictionary")
        finally:
            app.state.agent.nets.out_of = orig_out_of
        assert resp.status_code == 200
        assert resp.headers["cache-control"] == "no-store"
        assert app.state.agent.nets.knows(sid)
        assert worker_net_calls == []
        data = resp.json()
        assert data["branch"] == "hyg/checkout-fix"
        assert "Checkout.tsx" in data["files"]
        assert "useCart.ts" in data["files"]
        for term in ("Checkout", "useEffect", "applyDiscount", "components", "syncCart"):
            assert term in data["terms"]
        serialized = json.dumps(data)
        for forbidden in (
            SHORT_ENV_SECRET,
            SUB_ENV_SECRET,
            "EXAMPLE_TOKEN",
            "SAMPLE_SECRET",
            "TEMPLATE_KEY",
            "DIST_TOKEN",
            "DEFAULTS_TOKEN",
            "SCHEMA_TOKEN",
            ".env",
            "id_rsa",
            "server.pem",
            "credentials.json",
            "leakedOutsideSymbol",
            "hiddenFileFn",
            "credSecretVal99",
            "(hidden:",
        ):
            assert forbidden not in serialized

        # Branch containing a bare .env secret is dropped from branch and terms.
        git(repo, "checkout", "-qb", f"hyg/{SHORT_ENV_SECRET}-fix")
        proj_resp = client.get("/api/projects/dictionary", params={"path": str(repo)})
        assert proj_resp.status_code == 200
        proj_data = proj_resp.json()
        assert proj_data["branch"] is None
        assert SHORT_ENV_SECRET not in json.dumps(proj_data)


def test_dictionary_caps_terms_at_500(client: TestClient, tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "many")
    body = "\n".join(f"export function termName{i:04d}() {{ return {i}; }}" for i in range(650))
    (repo / "lots.ts").write_text(body)
    resp = client.get("/api/projects/dictionary", params={"path": str(repo)})
    assert resp.status_code == 200
    assert len(resp.json()["terms"]) == 500


def test_extract_identifiers_scrubs_each_unique_token_once(tmp_path: Path) -> None:
    (tmp_path / "sample.ts").write_text(
        "// author@example.com\n" + " ".join(["alphaToken", "betaToken", "gammaToken"] * 40)
    )
    calls: list[str] = []

    def counting_scrub(text: str) -> str:
        calls.append(text)
        return text.replace("author@example.com", "...")

    kept = _extract_identifiers(str(tmp_path), ["sample.ts"], counting_scrub)
    assert kept == ["alphaToken", "betaToken", "gammaToken"]
    # Once for the file text, plus at most once per unique surviving identifier.
    assert len(calls) == 4


def test_decisions_can_decide_rules_questions_snooze_and_clashes(client: TestClient, tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "proj")
    app: Any = client.app
    assert client.portal is not None

    s_safe = _make_session(client, repo, "Safe pytest")
    s_stake = _make_session(client, repo, "Deletes dist")
    s_unsandboxed = _make_session(client, repo, "Unsandboxed pytest")
    s_long = _make_session(client, repo, "Long command")
    s_diff = _make_session(client, repo, "Diff preview")
    s_write = _make_session(client, repo, "Write file")
    s_q = _make_session(client, repo, "Date format")
    s_secret = _make_session(client, repo, "Needs key")
    s_lost = _make_session(client, repo, "Lost lines")
    s_clash_multi = _make_session(client, repo, "Multi clash")
    s_clash_bin = _make_session(client, repo, "Binary clash")
    s_clash_one = _make_session(client, repo, "Single clash")
    s_clash_secret = _make_session(client, repo, "Secret clash")
    s_clash_long = _make_session(client, repo, "Long clash")
    s_clash_chars = _make_session(client, repo, "Wide clash")
    s_q_stale = _make_session(client, repo, "Stale question")
    s_snoozed = _make_session(client, repo, "Snoozed approval")

    long_cmd = "pytest " + " ".join(f"tests/test_part_{i:02d}.py" for i in range(10))
    assert len(long_cmd) > 80
    futures: list[asyncio.Future[str]] = []

    async def seed() -> None:
        futures.append(await _register_approval(app, _approval(s_safe, "a-safe", command="pytest -q", sandboxed=True)))
        futures.append(await _register_approval(app, _approval(s_stake, "a-stake", command="rm -rf dist", sandboxed=True)))
        futures.append(await _register_approval(app, _approval(s_unsandboxed, "a-unsbx", command="pytest -q", sandboxed=False)))
        futures.append(await _register_approval(app, _approval(s_long, "a-long", command=long_cmd, sandboxed=True)))
        futures.append(
            await _register_approval(
                app,
                _approval(s_diff, "a-diff", command="pytest -q", sandboxed=True, diff_preview="@@ -1 +1 @@\n-a\n+b\n"),
            )
        )
        futures.append(
            await _register_approval(
                app,
                _approval(
                    s_write,
                    "a-write",
                    tool="write_file",
                    sandboxed=True,
                    arguments={"path": "app.py", "content": "x = 1\n"},
                    diff_preview="@@ -0,0 +1 @@\n+x = 1\n",
                ),
            )
        )
        q = UserQuestion(
            id="q-7",
            session_id=s_q,
            tool_call_id="tc-q7",
            question="Which date format should it use?",
            options=["ISO 8601", "Day first"],
            allow_custom=True,
            created_at=utc_now(),
        )
        futures.append(await _register_question(app, q))
        futures.append(_register_secret(app, s_secret, "sec-1", "STRIPE_KEY"))
        # Stale question ID must not substitute another pending question.
        other_q = UserQuestion(
            id="q-other",
            session_id=s_q_stale,
            tool_call_id="tc-qother",
            question="Unrelated question?",
            options=["Yes", "No"],
            allow_custom=False,
            created_at=utc_now(),
        )
        await app.state.db.create_question(other_q)
        missing_q = UserQuestion(
            id="q-missing",
            session_id=s_q_stale,
            tool_call_id="tc-qmissing",
            question="Missing question?",
            options=["A", "B"],
            allow_custom=True,
            created_at=utc_now(),
        )
        stale_fut = app.state.agent.questions.register(missing_q, run_id="r-stale")
        futures.append(stale_fut)
        app.state.work.live(s_q_stale).asking["q-missing"] = (
            WorkAsks(kind="question", id="q-missing"),
            "Missing question?",
            False,
        )
        futures.append(await _register_approval(app, _approval(s_snoozed, "a-snz", command="pytest -q", sandboxed=True)))

        for sid, facts in (
            (s_lost, Facts(branch="hyg/lost", target="main", files=1, paths=["a.txt"], landed=Landed(state="lost", missing=3))),
            (s_clash_multi, Facts(branch="hyg/cm", target="main", files=1, paths=["a.txt"], clash=["a.txt"])),
            (s_clash_bin, Facts(branch="hyg/cb", target="main", files=1, paths=["img.png"], clash=["img.png"])),
            (s_clash_one, Facts(branch="hyg/co", target="main", files=1, paths=["a.txt"], clash=["a.txt"])),
            (s_clash_secret, Facts(branch="hyg/cs", target="main", files=1, paths=[".env"], clash=[".env"])),
            (s_clash_long, Facts(branch="hyg/cl", target="main", files=1, paths=["a.txt"], clash=["a.txt"])),
            (s_clash_chars, Facts(branch="hyg/cw", target="main", files=1, paths=["a.txt"], clash=["a.txt"])),
        ):
            app.state.work._records[sid] = WorkRecord(
                folder=str(repo),
                project=str(repo),
                target="main",
                facts=facts,
            )
            await app.state.db.update_session(sid, current_focus="seed")
            await app.state.db.begin_run(sid, utc_now())
            await app.state.db.end_run(sid, "completed")

        app.state.work._engine._program = Path("/fake-engine")

        async def fake_places(session: Any, other_id: str | None) -> ClashPlaces:
            if session.id == s_clash_multi:
                return ClashPlaces(
                    places=[
                        ClashPlace(id=1, path="a.txt", before=[], base=["a"], first=["b"], second=["c"], after=[]),
                        ClashPlace(id=2, path="a.txt", before=[], base=["x"], first=["y"], second=["z"], after=[]),
                    ],
                    whole_files=[],
                )
            if session.id == s_clash_bin:
                return ClashPlaces(places=[], whole_files=["img.png"])
            if session.id == s_clash_secret:
                return ClashPlaces(
                    places=[
                        ClashPlace(
                            id=1,
                            path=".env",
                            before=[],
                            base=["DB_PASS=old"],
                            first=["DB_PASS=mysecretword"],
                            second=["DB_PASS=othersecret"],
                            after=[],
                        )
                    ],
                    whole_files=[],
                )
            if session.id == s_clash_long:
                return ClashPlaces(
                    places=[
                        ClashPlace(
                            id=1,
                            path="a.txt",
                            before=[],
                            base=["base"],
                            first=[f"line {i}" for i in range(12)],
                            second=["other"],
                            after=[],
                        )
                    ],
                    whole_files=[],
                )
            if session.id == s_clash_chars:
                return ClashPlaces(
                    places=[
                        ClashPlace(
                            id=1,
                            path="a.txt",
                            before=[],
                            base=["base"],
                            first=["x" * 4100],
                            second=["other"],
                            after=[],
                        )
                    ],
                    whole_files=[],
                )
            return ClashPlaces(
                places=[ClashPlace(id=1, path="a.txt", before=[], base=["a"], first=["b"], second=["c"], after=[])],
                whole_files=[],
            )

        app.state.work.clashes.places = fake_places

    try:
        client.portal.call(seed)
        later_at = (datetime.now(UTC) + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        assert client.patch(f"/api/sessions/{s_snoozed}", json={"later": later_at}).status_code == 200

        resp = client.get("/api/decisions")
        assert resp.status_code == 200
        assert resp.headers["cache-control"] == "no-store"
        body = resp.json()
        by_id = {item["session_id"]: item for item in body["items"]}
        assert body["count"] == len(body["items"])
        assert body["estimated_seconds"] == sum(15 if item["can_decide"] else 25 for item in body["items"])
        assert s_snoozed not in by_id

        safe = by_id[s_safe]
        assert safe["can_decide"] is True
        assert safe["must_read_reason"] is None
        assert safe["asks"]["at_stake"] is False
        assert safe["asks"]["fits_banner"] is True
        assert safe["proof"]["kind"] == "command"
        assert safe["proof"]["text"] == "pytest -q"
        assert safe["actions"][0]["do"] == "allow"

        for sid in (
            s_stake,
            s_unsandboxed,
            s_long,
            s_diff,
            s_write,
            s_secret,
            s_lost,
            s_clash_multi,
            s_clash_bin,
            s_clash_secret,
            s_clash_long,
            s_clash_chars,
        ):
            item = by_id[sid]
            assert item["can_decide"] is False, sid
            assert item["must_read_reason"], sid
            assert all(act["do"] != "allow" for act in item["actions"]), sid

        assert by_id[s_diff]["must_read_reason"] == words.DECISION_MUST_READ_DIFF
        assert by_id[s_secret]["must_read_reason"] == words.DECISION_MUST_READ_SECRET
        assert by_id[s_lost]["must_read_reason"] == words.DECISION_MUST_READ_LOST
        assert by_id[s_clash_one]["can_decide"] is True
        sec_clash = by_id[s_clash_secret]
        assert sec_clash["proof"]["kind"] == "secret"
        assert sec_clash["must_read_reason"] == words.DECISION_MUST_READ_SECRET
        assert "mysecretword" not in json.dumps(sec_clash)
        assert "othersecret" not in json.dumps(sec_clash)
        assert sec_clash["actions"][0]["do"] == "review"
        assert by_id[s_clash_long]["must_read_reason"] == words.DECISION_MUST_READ_DIFF
        assert by_id[s_clash_chars]["must_read_reason"] == words.DECISION_MUST_READ_DIFF

        q_item = by_id[s_q]
        assert q_item["question_id"] == "q-7"
        assert q_item["options"] == ["ISO 8601", "Day first"]
        assert q_item["allow_custom"] is True
        assert q_item["can_decide"] is True
        assert q_item["actions"] == []

        q_stale = by_id[s_q_stale]
        assert q_stale["question_id"] == "q-missing"
        assert q_stale["can_decide"] is False
        assert q_stale["must_read_reason"] == words.DECISION_MUST_READ_QUESTION_MISSING

        # Approvals appear ahead of questions, secrets, lost, and clashes.
        whys = [item["why"] for item in body["items"]]
        assert whys.index("approval") < whys.index("question") < whys.index("secret") < whys.index("lost") < whys.index("clash")
    finally:
        client.portal.call(_cleanup_futures, futures)


def test_decisions_scrubs_bare_env_values_after_restart_and_in_subdirs(client: TestClient, tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "scrub")
    (repo / "sub").mkdir()
    (repo / "sub" / ".env").write_text(f"API_KEY={SHORT_ENV_SECRET}\n")
    s_cmd = _make_session(client, repo, f"Run {SHORT_ENV_SECRET}")
    s_q = _make_session(client, repo, "Question")
    s_err = _make_session(client, repo, "Error line")
    app: Any = client.app
    assert client.portal is not None
    futures: list[asyncio.Future[str]] = []

    async def seed() -> None:
        # Insert directly without running _note_approval so agent.nets starts cold, like after a restart.
        approval = _approval(s_cmd, "a-sec", command=f"echo {SHORT_ENV_SECRET}", sandboxed=True)
        await app.state.db.create_approval(approval)
        futures.append(app.state.agent.approvals.register(approval, run_id="r-sec"))
        app.state.work.live(s_cmd).asking[approval.id] = (
            WorkAsks(kind="approval", id=approval.id, at_stake=False, fits_banner=True),
            f"Waiting to run `echo {SHORT_ENV_SECRET}`",
            False,
        )
        question = UserQuestion(
            id="q-sec",
            session_id=s_q,
            tool_call_id="tc-qsec",
            question=f"Keep {SHORT_ENV_SECRET}?",
            options=[SHORT_ENV_SECRET, "rotate"],
            allow_custom=True,
            created_at=utc_now(),
        )
        await app.state.db.create_question(question)
        futures.append(app.state.agent.questions.register(question, run_id="r-qsec"))
        app.state.work.live(s_q).asking[question.id] = (
            WorkAsks(kind="question", id=question.id),
            f"Keep {SHORT_ENV_SECRET}?",
            False,
        )
        # Long error line where line_of (60 chars) would cut winter2026 to winter20 if run before scrubbing.
        app.state.work._records[s_err] = WorkRecord(folder=str(repo), project=str(repo), target="main")
        await app.state.db.begin_run(s_err, utc_now())
        await app.state.db.end_run(
            s_err,
            "error",
            f"https://service.internal/v1/workspaces/pr/{SHORT_ENV_SECRET}",
        )

    try:
        client.portal.call(seed)
        assert not app.state.agent.nets.knows(s_cmd)
        assert not app.state.agent.nets.knows(s_err)
        resp = client.get("/api/decisions")
        assert resp.status_code == 200
        assert app.state.agent.nets.knows(s_cmd)
        assert app.state.agent.nets.knows(s_err)
        raw = json.dumps(resp.json())
        assert SHORT_ENV_SECRET not in raw
        assert "winter20" not in raw
        by_id = {item["session_id"]: item for item in resp.json()["items"]}
        assert by_id[s_cmd]["asks"]["fits_banner"] is False
        assert by_id[s_cmd]["can_decide"] is False
        assert by_id[s_q]["options"][1] == "rotate"
        assert SHORT_ENV_SECRET not in by_id[s_q]["options"][0]
        assert by_id[s_q]["can_decide"] is False
        assert by_id[s_q]["must_read_reason"] == words.DECISION_MUST_READ_SECRET
        assert "winter20" not in by_id[s_err]["line"]
        assert "winter20" not in (by_id[s_err]["proof"]["text"] or "")
    finally:
        client.portal.call(_cleanup_futures, futures)


def test_decisions_supports_held_rule_steps(client: TestClient, tmp_path: Path) -> None:
    repo_a = make_repo(tmp_path / "rules-clean")
    repo_b = make_repo(tmp_path / "rules-proj")
    (repo_b / ".env").write_text(f"API_KEY={SHORT_ENV_SECRET}\n")
    s_a = _make_session(client, repo_a, "Clean session")
    app: Any = client.app

    async def fake_rule_steps() -> list[dict[str, Any]]:
        return [
            {
                "rule_id": "r-ext",
                "step_run_id": "sr-1",
                "payload_sha256": "deadbeef",
                "effect": "external_once",
                "is_uncertain": False,
                "can_decide": True,
                "title": "Post comment",
                "project": "rules-proj",
                "project_path": str(repo_b),
                "line": f"Send {SHORT_ENV_SECRET}",
                "proof_text": f"body={SHORT_ENV_SECRET}",
                "actions": [
                    {"do": "approve", "title": f"Approve {SHORT_ENV_SECRET}", "irreversible": True, "quiet": False},
                    {"do": "deny", "title": "Deny", "irreversible": False, "quiet": True},
                ],
            },
            {
                "rule_id": "r-chg",
                "step_run_id": "sr-2",
                "payload_sha256": "cafebabe",
                "effect": "change_rule",
                "is_uncertain": False,
                "title": "Edit rule",
                "project": "rules-proj",
                "line": "Update AGENTS.md",
            },
            {
                "rule_id": "r-unc",
                "step_run_id": "sr-3",
                "payload_sha256": "00112233",
                "effect": "local_copy",
                "is_uncertain": True,
                "title": "Interrupted step",
                "project": "rules-proj",
                "line": "Check whether this finished",
            },
            {
                "rule_id": "r-safe",
                "step_run_id": "sr-4",
                "payload_sha256": "44556677",
                "effect": "local_copy",
                "is_uncertain": False,
                "title": "Run local check",
                "project": "rules-proj",
                "line": "Waiting to run checks in copy",
            },
            {
                "rule_id": "r-cross",
                "step_run_id": "sr-5",
                "payload_sha256": "8899aabb",
                "effect": "local_copy",
                "session_id": s_a,
                "project_path": str(repo_b),
                "title": f"Deploy {SHORT_ENV_SECRET}",
                "project": "rules-proj",
                "line": f"Send {SHORT_ENV_SECRET}",
                "proof_text": f"body={SHORT_ENV_SECRET}",
            },
            {
                "rule_id": "r-diff",
                "step_run_id": "sr-6",
                "payload_sha256": "ccddeeff",
                "effect": "local_copy",
                "why": "rule_step",
                "proof_kind": "diff",
                "title": "Inspect diff",
                "project": "rules-proj",
                "line": "Changes ready",
            },
            {
                "rule_id": "r-q",
                "step_run_id": "sr-7",
                "payload_sha256": "11223344",
                "effect": "local_copy",
                "why": "question",
                "question_id": "rq-1",
                "options": ["Option A", "Option B"],
                "allow_custom": True,
                "title": "Pick option",
                "project": "rules-proj",
                "line": "Which option?",
            },
            {
                "rule_id": "r-title-sec",
                "step_run_id": "sr-8",
                "payload_sha256": "55667788",
                "effect": "local_copy",
                "project_path": str(repo_b),
                "title": f"Tag {SHORT_ENV_SECRET}",
                "project": "rules-proj",
                "line": "Waiting",
                "actions": [
                    {"do": "deny", "title": f"Deny {SHORT_ENV_SECRET}", "irreversible": False, "quiet": True},
                ],
            },
        ]

    app.state.decision_rule_steps = fake_rule_steps
    resp = client.get("/api/decisions")
    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] == 8
    raw = json.dumps(body)
    assert SHORT_ENV_SECRET not in raw
    by_step = {item["step_run_id"]: item for item in body["items"]}
    for step_id in ("sr-1", "sr-2", "sr-3", "sr-5", "sr-6", "sr-8"):
        item = by_step[step_id]
        assert item["can_decide"] is False, step_id
        assert item["must_read_reason"], step_id
        assert all(act["do"] in {"review", "deny", "refuse"} for act in item["actions"]), step_id
        assert item["payload_sha256"]
    assert by_step["sr-1"]["actions"][0]["do"] == "review"
    assert by_step["sr-3"]["is_uncertain"] is True
    assert by_step["sr-4"]["can_decide"] is True
    assert by_step["sr-4"]["actions"][0]["do"] == "allow"
    assert by_step["sr-6"]["must_read_reason"] == words.DECISION_MUST_READ_DIFF
    assert by_step["sr-7"]["can_decide"] is True
    assert by_step["sr-7"]["actions"] == []
