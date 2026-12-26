"""Persistence tests for preview pins, work proof fields, and private proof storage."""

from __future__ import annotations

import base64
import json
import os
import stat
import sys
import threading
import time
from pathlib import Path
from typing import get_args
from unittest.mock import AsyncMock, Mock

import aiosqlite
import pytest
from pydantic import ValidationError

from hypergravity_server.db import Database
from hypergravity_server.files.net import Nets
from hypergravity_server.models import (
    MAX_PREVIEW_PINS,
    ApprovalDecision,
    ApprovalDecisionRequest,
    ChatMessage,
    LastRun,
    PreviewPin,
    ProofStatus,
    SessionSummary,
    Work,
    WorkChecks,
)
from hypergravity_server.preview import proof as proof_mod
from hypergravity_server.preview.proof import (
    MAX_PROOF_ARTIFACT_BYTES,
    MAX_SESSION_PROOF_BYTES,
    apply_proof_capture,
    artifact_path,
    delete_session,
    folder_tree_digest,
    proof_root,
    proof_summary,
    read_artifact,
    save_artifact,
)
from hypergravity_server.preview.store import (
    add_allowed_origin,
    decode_pins,
    normalize_origin,
    normalize_pins,
)
from hypergravity_server.projects import ChosenCheck
from hypergravity_server.work import Facts, Now, ProofRecord, WorkRecord, is_proof_stale, work_of
from hypergravity_server.work_checks import WorkChecker

JPEG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
MP4_HEADER = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2"


def _session(outcome: str | None = "completed", **more: object) -> SessionSummary:
    run = None if outcome is None else LastRun(outcome=outcome, ended_at="2026-12-26T02:14:00Z")  # type: ignore[arg-type]
    data: dict[str, object] = {
        "id": "s1",
        "title": "Checkout flow",
        "workspace_path": "/work/harbor",
        "agent_mode": "agent",
        "model_id": "default",
        "created_at": "2026-12-26T02:00:00Z",
        "updated_at": "2026-12-26T02:14:00Z",
        "message_count": 0 if outcome is None else 2,
        "last_run": run,
    }
    data.update(more)
    return SessionSummary(**data)  # type: ignore[arg-type]


def _pin(index: int = 1, **more: object) -> PreviewPin:
    data: dict[str, object] = {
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


def _user_msg(
    session_id: str = "s1",
    *,
    msg_id: str = "m1",
    role: str = "user",
    content: str = "Make it indigo",
    pins: list[PreviewPin] | None = None,
) -> ChatMessage:
    return ChatMessage(
        id=msg_id,
        session_id=session_id,
        role=role,  # type: ignore[arg-type]
        content=content,
        created_at="2026-12-26T02:14:00Z",
        pins=pins or [],
    )


def test_approval_decision_includes_allow_site() -> None:
    assert "allow_site" in get_args(ApprovalDecision)
    req = ApprovalDecisionRequest(decision="allow_site")
    assert req.decision == "allow_site"


def test_chat_message_pins_round_trip_and_cap() -> None:
    older = ChatMessage(
        id="m0",
        session_id="s1",
        role="user",
        content="Hello",
        created_at="2026-12-26T02:00:00Z",
    )
    assert older.pins == []

    many = [_pin(i) for i in range(MAX_PREVIEW_PINS + 3)]
    msg = _user_msg(pins=many)
    assert len(msg.pins) == MAX_PREVIEW_PINS
    assert msg.pins[0].id == "pin_0"
    assert msg.pins[-1].id == f"pin_{MAX_PREVIEW_PINS - 1}"

    reloaded = ChatMessage.model_validate_json(msg.model_dump_json())
    assert reloaded.pins == msg.pins

    with pytest.raises(ValidationError):
        PreviewPin(rect=[1, 2, 3])
    with pytest.raises(ValidationError):
        PreviewPin(rect=[1, 2, float("nan"), 4])


async def test_messages_pins_json_migration_and_persistence(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    async with aiosqlite.connect(str(db_path)) as conn:
        await conn.execute(
            """
            CREATE TABLE sessions (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                workspace_path TEXT NOT NULL,
                model_id TEXT NOT NULL,
                auto_approve INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        await conn.execute(
            """
            CREATE TABLE messages (
                id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL DEFAULT '',
                reasoning_content TEXT,
                image_data_urls_json TEXT NOT NULL DEFAULT '[]',
                tool_calls_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                seq INTEGER NOT NULL
            )
            """
        )
        await conn.execute(
            "INSERT INTO sessions VALUES ('s1', 'Legacy', '/work', 'm', 0, '2026-12-26T00:00:00Z', '2026-12-26T00:00:00Z')"
        )
        await conn.execute(
            "INSERT INTO messages VALUES ('m0', 's1', 'user', 'Old', NULL, '[]', '[]', '2026-12-26T00:00:00Z', 1)"
        )
        await conn.commit()

    db = Database(db_path)
    await db.init()

    async with aiosqlite.connect(str(db_path)) as conn:
        async with conn.execute("PRAGMA table_info(messages)") as cur:
            cols = {row[1] for row in await cur.fetchall()}
    assert "pins_json" in cols

    dom_pin = _pin(1)
    sim_pin = _pin(2, kind="simulator", source_file=None, source_line=None, selector=None, label="Submit button")
    await db.add_message(_user_msg(msg_id="m1", pins=[dom_pin, sim_pin]))
    await db.add_message(_user_msg(msg_id="m2", content="No pins"))

    messages = await db.list_messages("s1")
    assert [m.id for m in messages] == ["m0", "m1", "m2"]
    assert messages[0].pins == []
    assert messages[1].pins == [dom_pin, sim_pin]
    assert messages[2].pins == []

    async with aiosqlite.connect(str(db_path)) as conn:
        async with conn.execute("SELECT id, pins_json FROM messages ORDER BY seq") as cur:
            raw_rows = dict(await cur.fetchall())
    assert raw_rows["m0"] is None
    assert raw_rows["m2"] is None
    assert decode_pins(raw_rows["m1"]) == [dom_pin, sim_pin]

    updated_msg = messages[1].model_copy(update={"pins": [dom_pin]})
    await db.update_message(updated_msg)
    assert (await db.list_messages("s1"))[1].pins == [dom_pin]

    # One bad or newer-schema pin entry must not break loading the session transcript.
    mixed_pins = json.dumps(
        [
            {"id": "p1", "kind": "canvas", "label": "Chart"},
            {"rect": [1, 2]},
            "bad",
            {"id": "p2", "kind": "dom", "label": "Save"},
        ]
    )
    async with aiosqlite.connect(str(db_path)) as conn:
        await conn.execute(
            "INSERT INTO messages (id, session_id, role, content, created_at, seq, pins_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("m3", "s1", "user", "Mixed pins", "2026-12-26T02:15:00Z", 4, mixed_pins),
        )
        await conn.commit()

    decoded = decode_pins(mixed_pins)
    assert [pin.id for pin in decoded] == ["p2"]
    m3 = (await db.list_messages("s1"))[3]
    assert [pin.id for pin in m3.pins] == ["p2"]

    # Unknown newer-schema entries must survive update_message (both mixed and all-unknown).
    await db.update_message(m3.model_copy(update={"content": "Updated text"}))
    async with aiosqlite.connect(str(db_path)) as conn:
        async with conn.execute("SELECT pins_json FROM messages WHERE id = 'm3'") as cur:
            row = await cur.fetchone()
    assert row is not None
    raw_after_update = json.loads(row[0])
    assert {"id": "p1", "kind": "canvas", "label": "Chart"} in raw_after_update
    assert {"rect": [1, 2]} in raw_after_update
    assert "bad" in raw_after_update
    assert any(isinstance(item, dict) and item.get("id") == "p2" for item in raw_after_update)

    all_unknown = json.dumps([{"id": "p9", "kind": "canvas", "label": "Future"}])
    async with aiosqlite.connect(str(db_path)) as conn:
        await conn.execute(
            "INSERT INTO messages (id, session_id, role, content, created_at, seq, pins_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("m4", "s1", "user", "Future pins", "2026-12-26T02:16:00Z", 5, all_unknown),
        )
        await conn.commit()
    m4 = (await db.list_messages("s1"))[4]
    assert m4.pins == []
    await db.update_message(m4.model_copy(update={"content": "Future pins edited"}))
    async with aiosqlite.connect(str(db_path)) as conn:
        async with conn.execute("SELECT pins_json FROM messages WHERE id = 'm4'") as cur:
            row = await cur.fetchone()
    assert row is not None and json.loads(row[0]) == [{"id": "p9", "kind": "canvas", "label": "Future"}]

    with pytest.raises(ValidationError):
        normalize_pins([{"id": "p1", "kind": "canvas", "label": "Chart"}])


async def test_db_said_scrubs_pins_json_even_for_user_messages(tmp_path: Path) -> None:
    project = tmp_path / "app"
    project.mkdir()
    secret = "sk_live_supersecretvalue123456"
    alpha_secret = "AKIAIOSFODNN7EXAMPLE"
    (project / ".env").write_text(
        f"STRIPE_SECRET_KEY={secret}\nAWS_ACCESS_KEY_ID={alpha_secret}\n"
    )

    nets = Nets()
    await nets.begin("s1", str(project))

    db = Database(tmp_path / "test.db")
    await db.init()
    db.without_values = nets.out_of
    await db.create_session(session_id="s1", title="Pay", workspace_path=str(project), model_id="m")

    crop = "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQ=="
    png_crop = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n\x00\x00").decode("ascii")
    webp_crop = "data:image/webp;base64," + base64.b64encode(b"RIFF\x00\x00\x00\x00WEBPVP8 ").decode("ascii")
    gif_crop = "data:image/gif;base64," + base64.b64encode(b"GIF89a\x01\x00").decode("ascii")
    pin = _pin(
        1,
        id=f"pin_{secret}",
        role=f"role_{secret}",
        label=f"Key {secret}",
        text=f"Value={secret}",
        selector=f'[data-token="{secret}"]',
        source_file=f"src/{secret}.tsx",
        image_data_url=crop,
    )
    bad_image_pin = _pin(2, image_data_url=f"Bearer {secret}")
    fake_data_url_pin = _pin(3, image_data_url=f"data:image/jpeg;base64,{secret}")
    alpha_data_url_pin = _pin(4, image_data_url=f"data:image/jpeg;base64,{alpha_secret}")
    spaced_data_url_pin = _pin(5, image_data_url=f"{crop} {alpha_secret}")
    tab_data_url_pin = _pin(6, image_data_url=f"{crop}\t{alpha_secret}")
    wrong_magic_pin = _pin(7, image_data_url=f"data:image/png;base64,/9j/4AAQSkZJRgABAQ== {alpha_secret}")
    valid_other_pin = _pin(8, image_data_url=png_crop)
    user_msg = _user_msg(
        content=f"Please rotate {secret}",
        pins=[
            pin,
            bad_image_pin,
            fake_data_url_pin,
            alpha_data_url_pin,
            spaced_data_url_pin,
            tab_data_url_pin,
            wrong_magic_pin,
            valid_other_pin,
        ],
    )
    content, _, _, pins_json, _ = db._said(user_msg)
    assert content == f"Please rotate {secret}"
    assert pins_json is not None and secret not in pins_json and alpha_secret not in pins_json
    parsed = json.loads(pins_json)
    assert parsed[0]["id"] == "pin_(hidden: STRIPE_SECRET_KEY)"
    assert parsed[0]["role"] == "role_(hidden: STRIPE_SECRET_KEY)"
    assert parsed[0]["label"] == "Key (hidden: STRIPE_SECRET_KEY)"
    assert parsed[0]["text"] == "Value=(hidden: STRIPE_SECRET_KEY)"
    assert parsed[0]["selector"] == '[data-token="(hidden: STRIPE_SECRET_KEY)"]'
    assert parsed[0]["source_file"] == "src/(hidden: STRIPE_SECRET_KEY).tsx"
    assert parsed[0]["image_data_url"] == crop
    assert parsed[1]["image_data_url"] == "Bearer (hidden: STRIPE_SECRET_KEY)"
    assert parsed[2]["image_data_url"] == "data:image/jpeg;base64,(hidden: STRIPE_SECRET_KEY)"
    assert parsed[3]["image_data_url"] == "data:image/jpeg;base64,(hidden: AWS_ACCESS_KEY_ID)"
    assert parsed[4]["image_data_url"] == f"{crop} (hidden: AWS_ACCESS_KEY_ID)"
    assert parsed[5]["image_data_url"] == f"{crop}\t(hidden: AWS_ACCESS_KEY_ID)"
    assert alpha_secret not in parsed[6]["image_data_url"]
    assert parsed[7]["image_data_url"] == png_crop

    # Ensure WEBP and GIF magic headers pass through unchanged as well.
    for url in (webp_crop, gif_crop):
        extra_msg = _user_msg(msg_id="m_extra", pins=[_pin(1, image_data_url=url)])
        _, _, _, extra_json, _ = db._said(extra_msg)
        assert extra_json is not None and json.loads(extra_json)[0]["image_data_url"] == url

    saved = await db.add_message(user_msg)
    assert saved is not None
    assert saved.pins[0].id == "pin_(hidden: STRIPE_SECRET_KEY)"
    assert saved.pins[0].role == "role_(hidden: STRIPE_SECRET_KEY)"
    assert saved.pins[0].label == "Key (hidden: STRIPE_SECRET_KEY)"
    assert saved.pins[0].text == "Value=(hidden: STRIPE_SECRET_KEY)"
    assert saved.pins[0].selector == '[data-token="(hidden: STRIPE_SECRET_KEY)"]'
    assert saved.pins[0].source_file == "src/(hidden: STRIPE_SECRET_KEY).tsx"
    assert saved.pins[0].image_data_url == crop
    assert saved.pins[1].image_data_url is not None and secret not in saved.pins[1].image_data_url
    assert saved.pins[2].image_data_url is not None and secret not in saved.pins[2].image_data_url
    assert saved.pins[3].image_data_url is not None and alpha_secret not in saved.pins[3].image_data_url
    assert saved.pins[4].image_data_url is not None and alpha_secret not in saved.pins[4].image_data_url
    assert saved.pins[5].image_data_url is not None and alpha_secret not in saved.pins[5].image_data_url

    async with aiosqlite.connect(str(db.db_path)) as conn:
        async with conn.execute("SELECT content, pins_json FROM messages WHERE id = 'm1'") as cur:
            row = await cur.fetchone()
    assert row is not None
    assert row[0] == f"Please rotate {secret}"
    assert secret not in str(row[1])

    listed = await db.list_messages("s1")
    for saved_pin in listed[0].pins:
        assert secret not in saved_pin.model_dump_json()

    steer_msg = _user_msg(msg_id="m2", role="steer", content=f"Steer {secret}", pins=[pin])
    steer_content, _, _, steer_pins_json, _ = db._said(steer_msg)
    assert secret not in steer_content
    assert steer_pins_json is not None and secret not in steer_pins_json


def test_origin_validation_and_dedup() -> None:
    assert normalize_origin("https://docs.stripe.com") == "https://docs.stripe.com"
    assert normalize_origin("https://DOCS.STRIPE.COM:443/") == "https://docs.stripe.com"
    assert normalize_origin("http://127.0.0.1:5173") == "http://127.0.0.1:5173"
    assert normalize_origin("http://127.0.0.1:80") == "http://127.0.0.1"
    assert normalize_origin("http://[::1]:3000") == "http://[::1]:3000"

    for bad in (
        "",
        "https://*.stripe.com",
        "https://docs.stripe.com/api",
        "https://docs.stripe.com?a=1",
        "https://docs.stripe.com?",
        "https://docs.stripe.com#top",
        "https://user:pass@docs.stripe.com",
        "https://@docs.stripe.com",
        "javascript:alert(1)",
        "file:///etc/passwd",
        "https://docs.stripe.com:99999",
        "https://docs.stripe.com\\evil",
        "https://docs.stripe.com\x00.evil.com",
        "https://docs.stripe.com%2fevil.com",
        "https://docs.stripe.com\u200b",
        "https://docs.stripe.com\x7f",
        "https://docs.stripe.com\r\n",
        "\thttps://docs.stripe.com",
        "https://\u00a0docs.stripe.com",
        "https://docs.stripe.com\u3000",
        "https://[docs.stripe.com]",
        "https://[127.0.0.1]:8080",
        "https://[docs.stripe.com]:443",
    ):
        assert normalize_origin(bad) is None, bad

    origins = add_allowed_origin(
        ["https://DOCS.STRIPE.COM:443/", "https://*.stripe.com"],
        "https://docs.stripe.com",
    )
    assert origins == ["https://docs.stripe.com"]
    origins = add_allowed_origin(origins, "http://127.0.0.1:5173")
    assert origins == ["https://docs.stripe.com", "http://127.0.0.1:5173"]
    with pytest.raises(ValueError):
        add_allowed_origin(origins, "https://*.stripe.com")


async def test_work_record_preview_fields_persist_cleanly(tmp_path: Path) -> None:
    db = Database(tmp_path / "work.db")
    await db.init()
    await db.create_session(session_id="s1", title="Preview", workspace_path=str(tmp_path), model_id="m")

    legacy = WorkRecord.model_validate_json('{"folder": "/work/app"}')
    assert legacy.preview_url is None
    assert legacy.allowed_origins == []
    assert legacy.simulator_udid is None
    assert legacy.proof is None

    proof = ProofRecord(
        before_id="p_before",
        after_id="p_after",
        recording_id="p_rec",
        before_tree="1f9a2b",
        after_tree="8c4d0e",
        source="app",
        size="phone",
        captured_at="2026-12-26T02:14:00Z",
        had_sign_in=True,
    )
    record = WorkRecord(
        folder="/work/app",
        preview_url="http://127.0.0.1:5173",
        allowed_origins=["https://*.stripe.com", "https://DOCS.STRIPE.COM:443/", "https://docs.stripe.com"],
        simulator_udid="SIM-1234",
        proof=proof,
    )
    assert record.allowed_origins == ["https://docs.stripe.com"]
    await db.save_work("s1", record.model_dump_json(exclude_defaults=True))
    loaded = WorkRecord.model_validate_json((await db.load_work())["s1"])
    assert loaded.preview_url == "http://127.0.0.1:5173"
    assert loaded.allowed_origins == ["https://docs.stripe.com"]
    assert loaded.simulator_udid == "SIM-1234"
    assert loaded.proof == proof


def test_work_proof_and_checks_flags() -> None:
    proof = ProofRecord(before_id="p_before", after_id="p_after", before_tree="t1", after_tree="t2", had_sign_in=True)
    tests = ChosenCheck(id="t", name="pytest", command="pytest -q")

    fresh_repo = Facts(branch="hyg/ui", is_own_folder=True, target="main", files=2, open_files=2, tree="t2")
    work = work_of(_session(), WorkRecord(folder="/work/harbor", root="/work/harbor", proof=proof, facts=fresh_repo), Now(checks=[tests]))
    assert work.checks is not None
    assert (work.checks.has_proof, work.checks.proof_stale) == (True, False)
    assert work.proof == ProofStatus(has_proof=True, proof_stale=False, had_sign_in=True)

    no_chosen = work_of(_session(), WorkRecord(folder="/work/harbor", root="/work/harbor", proof=proof, facts=fresh_repo), Now())
    assert no_chosen.checks == WorkChecks(state="none", has_proof=True, proof_stale=False)
    assert no_chosen.proof == ProofStatus(has_proof=True, proof_stale=False, had_sign_in=True)

    stale_repo = fresh_repo.model_copy(update={"tree": "t3"})
    stale_work = work_of(_session(), WorkRecord(folder="/work/harbor", root="/work/harbor", proof=proof, facts=stale_repo), Now(checks=[tests]))
    assert stale_work.checks is not None
    assert (stale_work.checks.has_proof, stale_work.checks.proof_stale) == (True, True)
    assert stale_work.proof == ProofStatus(has_proof=True, proof_stale=True, had_sign_in=True)

    before_only = ProofRecord(before_id="p_before", before_tree="t1")
    before_work = work_of(_session(), WorkRecord(folder="/work/harbor", root="/work/harbor", proof=before_only, facts=stale_repo), Now())
    assert before_work.checks is not None
    assert (before_work.checks.has_proof, before_work.checks.proof_stale) == (True, False)
    assert before_work.proof == ProofStatus(has_proof=True, proof_stale=False, had_sign_in=False)

    clean_repo = Facts(branch="main", target="main", files=0, tree="t3")
    clean_work = work_of(_session(), WorkRecord(folder="/work/harbor", root="/work/harbor", proof=proof, facts=clean_repo), Now())
    assert clean_work.checks is None
    assert clean_work.proof == ProofStatus(has_proof=True, proof_stale=True, had_sign_in=True)

    non_git_unknown = work_of(_session(), WorkRecord(folder="/work/site", root="/work/site", proof=proof, facts=Facts(is_repo=False)), Now())
    assert non_git_unknown.checks is None
    assert non_git_unknown.proof == ProofStatus(has_proof=True, proof_stale=False, had_sign_in=True)

    non_git_fresh = work_of(
        _session(),
        WorkRecord(folder="/work/site", root="/work/site", proof=proof.model_copy(update={"after_tree": "dir:1"}), facts=Facts(is_repo=False, tree="dir:1")),
        Now(),
    )
    assert non_git_fresh.proof == ProofStatus(has_proof=True, proof_stale=False, had_sign_in=True)

    non_git_stale = work_of(
        _session(),
        WorkRecord(folder="/work/site", root="/work/site", proof=proof.model_copy(update={"after_tree": "dir:1"}), facts=Facts(is_repo=False)),
        Now(current_tree="dir:2"),
    )
    assert non_git_stale.proof == ProofStatus(has_proof=True, proof_stale=True, had_sign_in=True)

    unseen_git = work_of(_session(), WorkRecord(folder="/work/harbor", root="/work/harbor", proof=proof, facts=fresh_repo), Now(unseen=1))
    assert unseen_git.checks is not None and unseen_git.checks.proof_stale is True
    assert unseen_git.proof == ProofStatus(has_proof=True, proof_stale=True, had_sign_in=True)

    looking_git = work_of(
        _session(),
        WorkRecord(folder="/work/harbor", root="/work/harbor", touched=["a.py"], proof=proof, facts=Facts(branch="main", target="main", files=0, tree="t2")),
        Now(is_looking=True),
    )
    assert looking_git.checks is not None and looking_git.checks.proof_stale is True
    assert looking_git.proof == ProofStatus(has_proof=True, proof_stale=True, had_sign_in=True)

    before_unseen = work_of(_session(), WorkRecord(folder="/work/harbor", root="/work/harbor", proof=before_only, facts=fresh_repo), Now(unseen=1))
    assert before_unseen.proof == ProofStatus(has_proof=True, proof_stale=False, had_sign_in=False)

    new_work = work_of(_session(outcome=None), WorkRecord(proof=proof), Now())
    assert new_work.checks is None
    assert new_work.proof == ProofStatus(has_proof=True, proof_stale=False, had_sign_in=True)

    no_engine = work_of(_session(), WorkRecord(folder="/work/site", proof=proof), Now(has_engine=False))
    assert no_engine.checks is None
    assert no_engine.proof == ProofStatus(has_proof=True, proof_stale=False, had_sign_in=True)

    empty = work_of(_session(), WorkRecord(folder="/work/harbor", root="/work/harbor", facts=fresh_repo), Now())
    assert empty.proof is None
    assert empty.checks is not None and not empty.checks.has_proof and not empty.checks.proof_stale


async def test_checklist_proof_summary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("<h1>Before</h1>\n")
    digest = folder_tree_digest(site)
    assert digest.startswith("dir:")

    proof = ProofRecord(
        before_id="p_before",
        after_id="p_after",
        before_tree="t0",
        after_tree=digest,
        captured_at="2026-12-26T02:14:00Z",
        had_sign_in=False,
    )
    record = WorkRecord(folder=str(site), proof=proof, facts=Facts(is_repo=False))

    engine = Mock()
    engine.is_there = False
    engine.ask = AsyncMock(return_value={"checks": []})
    projects = Mock()
    projects.of = Mock(return_value=Mock(checks=[], checks_by_itself=False, rounds=3))
    keeper = Mock()
    keeper.project_of = Mock(return_value=str(site))
    keeper.live = Mock(return_value=Mock(checking=None, unseen=set(), is_looking=False))
    keeper.record_of = Mock(return_value=record)

    checker = WorkChecker(Mock(), engine, projects, keeper)
    session = _session(workspace_path=str(site))

    fresh = await checker.listed(session)
    assert fresh.proof is not None
    assert fresh.proof.before_url == "/api/sessions/s1/proof/p_before"
    assert fresh.proof.after_url == "/api/sessions/s1/proof/p_after"
    assert fresh.proof.recording_url is None
    assert fresh.proof.is_stale is False

    (site / "index.html").write_text("<h1>After edit</h1>\n")
    stale = await checker.listed(session)
    assert stale.proof is not None and stale.proof.is_stale is True

    # A fresh non-Git session before `record.facts` exists still detects stale proof.
    record.facts = None
    no_facts_stale = await checker.listed(session)
    assert no_facts_stale.proof is not None and no_facts_stale.proof.is_stale is True

    record.proof = proof.model_copy(update={"after_tree": "legacy-unprefixed"})
    no_facts_unprefixed = await checker.listed(session)
    assert no_facts_unprefixed.proof is not None and no_facts_unprefixed.proof.is_stale is True

    record.facts = Facts(is_repo=True, tree="git-tree-1")
    record.proof = proof.model_copy(update={"after_tree": "git-tree-1"})
    git_fresh = await checker.listed(session)
    assert git_fresh.proof is not None and git_fresh.proof.is_stale is False

    # Pending unseen edits mark listed proof stale to match Work.proof.
    keeper.live.return_value = Mock(checking=None, unseen={"src/App.tsx"}, is_looking=False)
    git_unseen = await checker.listed(session)
    assert git_unseen.proof is not None and git_unseen.proof.is_stale is True
    assert work_of(session, record, Now(unseen=1)).proof == ProofStatus(
        has_proof=True, proof_stale=True, had_sign_in=False
    )
    keeper.live.return_value = Mock(checking=None, unseen=set(), is_looking=True)
    record.touched = ["src/App.tsx"]
    git_looking = await checker.listed(session)
    assert git_looking.proof is not None and git_looking.proof.is_stale is True
    record.touched = []
    keeper.live.return_value = Mock(checking=None, unseen=set(), is_looking=False)

    record.facts = Facts(is_repo=True, tree="git-tree-2")
    git_stale = await checker.listed(session)
    assert git_stale.proof is not None and git_stale.proof.is_stale is True

    # Git sessions without `facts` or `facts.tree` ask the engine for the current tree.
    from hypergravity_server import work_checks as work_checks_mod

    monkeypatch.setattr(work_checks_mod, "git_ask", AsyncMock(return_value=str(site)))
    engine.is_there = True

    async def fake_ask(what: str, **kwargs: object) -> dict[str, object]:
        if what == "facts":
            return {"is_repo": True, "tree": "git-tree-2"}
        return {"checks": []}

    engine.ask = AsyncMock(side_effect=fake_ask)
    record.proof = proof.model_copy(update={"after_tree": "git-tree-1"})
    record.facts = None
    assert (await checker.listed(session)).proof.is_stale is True  # type: ignore[union-attr]
    record.facts = Facts(is_repo=True, tree=None)
    assert (await checker.listed(session)).proof.is_stale is True  # type: ignore[union-attr]
    record.proof = proof.model_copy(update={"after_tree": "git-tree-2"})
    assert (await checker.listed(session)).proof.is_stale is False  # type: ignore[union-attr]

    record.proof = None
    assert (await checker.listed(session)).proof is None


def test_proof_store_save_read_permissions_and_magic_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "home" / "hypergravity.db"
    monkeypatch.setenv("HYPERGRAVITY_DB", str(db_file))
    assert proof_root() == tmp_path / "home" / "proof"

    before = save_artifact("s1", "before", JPEG_BYTES, artifact_id="p_before")
    assert before.path == proof_root() / "s1" / "p_before.jpg"
    assert stat.S_IMODE(before.path.stat().st_mode) == 0o600
    assert stat.S_IMODE(before.path.parent.stat().st_mode) == 0o700
    assert read_artifact("s1", "p_before") == (JPEG_BYTES, "image/jpeg")

    rec = save_artifact("s1", "recording", MP4_HEADER + b"\x00" * 32, artifact_id="p_rec")
    assert rec.path == proof_root() / "s1" / "p_rec.mp4"
    assert stat.S_IMODE(rec.path.stat().st_mode) == 0o600
    assert read_artifact("s1", "p_rec") == (MP4_HEADER + b"\x00" * 32, "video/mp4")

    # Failing to write a replacement keeps the previous file under the other extension.
    kept_mp4 = save_artifact("s1", "recording", MP4_HEADER + b"\x00" * 32, artifact_id="p_keep")
    (proof_root() / "s1" / "p_keep.jpg").mkdir()
    with pytest.raises(ValueError):
        save_artifact("s1", "after", JPEG_BYTES, artifact_id="p_keep")
    assert kept_mp4.path.exists()
    (proof_root() / "s1" / "p_keep.jpg").rmdir()

    real_write = proof_mod._write_private_bytes

    def fail_write(dest: Path, data: bytes) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(proof_mod, "_write_private_bytes", fail_write)
    with pytest.raises(OSError, match="disk full"):
        save_artifact("s1", "after", JPEG_BYTES, artifact_id="p_keep")
    assert kept_mp4.path.exists()
    assert not (proof_root() / "s1" / "p_keep.jpg").exists()
    monkeypatch.setattr(proof_mod, "_write_private_bytes", real_write)

    # Replacing an ID with the other media kind removes the old file extension after write succeeds.
    replaced = save_artifact("s1", "after", JPEG_BYTES, artifact_id="p_rec")
    assert replaced.path.suffix == ".jpg"
    assert not rec.path.exists()

    with pytest.raises(ValueError):
        save_artifact("s1", "before", b"")
    with pytest.raises(ValueError):
        save_artifact("s1", "before", b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
    with pytest.raises(ValueError):
        save_artifact("s1", "before", MP4_HEADER)
    with pytest.raises(ValueError):
        save_artifact("s1", "recording", JPEG_BYTES)
    with pytest.raises(ValueError):
        save_artifact("s1", "recording", b"<html>not a video</html>")
    with pytest.raises(ValueError):
        save_artifact("s1", "before", JPEG_BYTES, max_artifact_bytes=8)

    record = apply_proof_capture(None, kind="before", artifact_id="p_before", tree="t1", had_sign_in=True)
    record = apply_proof_capture(record, kind="after", artifact_id="p_after", tree="t2", had_sign_in=False)
    assert record.before_id == "p_before" and record.after_id == "p_after"
    assert record.before_tree == "t1" and record.after_tree == "t2"
    assert record.had_sign_in is True

    # Saving a recording does not hide an outdated after screenshot.
    with_rec = apply_proof_capture(record, kind="recording", artifact_id="p_rec", tree="t3")
    assert with_rec.after_tree == "t2" and with_rec.recording_tree == "t3"
    assert is_proof_stale(with_rec, "t3") is True
    assert is_proof_stale(with_rec, "t2") is True
    refreshed = apply_proof_capture(with_rec, kind="after", artifact_id="p_after2", tree="t3")
    assert is_proof_stale(refreshed, "t3") is False
    assert is_proof_stale(refreshed, "t4") is True

    rec_only = apply_proof_capture(None, kind="recording", artifact_id="p_rec", tree="t2")
    assert is_proof_stale(rec_only, "t2") is False
    assert is_proof_stale(rec_only, "t3") is True

    summary = proof_summary("s1", record, current_tree="t3")
    assert summary is not None
    assert summary.before_url == "/api/sessions/s1/proof/p_before"
    assert summary.after_url == "/api/sessions/s1/proof/p_after"
    assert summary.is_stale is True
    assert summary.had_sign_in is True


def test_proof_store_caps_session_at_50mb_pruning_oldest_unpinned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert MAX_SESSION_PROOF_BYTES == 50 * 1024 * 1024
    assert MAX_PROOF_ARTIFACT_BYTES == 20 * 1024 * 1024
    root = tmp_path / "proof"

    chunk = MP4_HEADER + b"\x00" * (18 * 1024 * 1024 - len(MP4_HEADER))
    first = save_artifact("s1", "recording", chunk, artifact_id="p_1", root=root)
    second = save_artifact("s1", "recording", chunk, artifact_id="p_2", root=root)
    os.utime(first.path, (1000, 1000))
    os.utime(second.path, (2000, 2000))

    seen_before_write: list[int] = []
    real_write = proof_mod._write_private_bytes

    def spy_write(dest: Path, data: bytes) -> None:
        total = sum(p.stat().st_size for p in dest.parent.iterdir() if p.is_file() and not p.name.startswith("."))
        seen_before_write.append(total)
        real_write(dest, data)

    monkeypatch.setattr(proof_mod, "_write_private_bytes", spy_write)
    third = save_artifact("s1", "recording", chunk, artifact_id="p_3", root=root)
    assert seen_before_write == [18 * 1024 * 1024]
    assert third.pruned == ("p_1",)
    assert not first.path.exists()
    assert second.path.exists() and third.path.exists()
    assert not any(p.name.startswith(".") for p in (root / "s1").iterdir())

    # A failed write restores staged prune backups so prior proofs are not lost.
    def fail_write(dest: Path, data: bytes) -> None:
        raise OSError("disk full")

    os.utime(second.path, (1000, 1000))
    os.utime(third.path, (2000, 2000))
    monkeypatch.setattr(proof_mod, "_write_private_bytes", fail_write)
    with pytest.raises(OSError, match="disk full"):
        save_artifact("s1", "recording", chunk, artifact_id="p_4", root=root)
    assert second.path.exists() and third.path.exists()
    assert not (root / "s1" / "p_4.mp4").exists()
    assert not any(p.name.startswith(".") for p in (root / "s1").iterdir())
    monkeypatch.setattr(proof_mod, "_write_private_bytes", real_write)

    # Pinned artifacts plus the new write exceeding 50 MB are rejected without exceeding the cap.
    big = MP4_HEADER + b"\x00" * (20 * 1024 * 1024 - len(MP4_HEADER))
    b1 = save_artifact("s3", "recording", big, artifact_id="p_b1", root=root)
    b2 = save_artifact("s3", "recording", big, artifact_id="p_b2", pinned_ids=("p_b1",), root=root)
    with pytest.raises(ValueError):
        save_artifact("s3", "recording", big, artifact_id="p_b3", pinned_ids=("p_b1", "p_b2"), root=root)
    assert b1.path.exists() and b2.path.exists()
    assert not (root / "s3" / "p_b3.mp4").exists()
    assert sum(p.stat().st_size for p in (root / "s3").iterdir()) == 40 * 1024 * 1024

    # Pinned artifacts are skipped when older unpinned ones can be removed.
    small = JPEG_BYTES + b"\x00" * 100
    a = save_artifact("s2", "before", small, artifact_id="p_a", max_session_bytes=260, root=root)
    b = save_artifact("s2", "after", small, artifact_id="p_b", pinned_ids=("p_a",), max_session_bytes=260, root=root)
    os.utime(a.path, (1000, 1000))
    os.utime(b.path, (2000, 2000))
    c = save_artifact("s2", "after", small, artifact_id="p_c", pinned_ids=("p_a",), max_session_bytes=260, root=root)
    assert c.pruned == ("p_b",)
    assert a.path.exists() and c.path.exists() and not b.path.exists()


def test_proof_store_serializes_concurrent_saves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "proof"
    real_write = proof_mod._write_private_bytes
    entered_a = threading.Event()
    release_a = threading.Event()
    order: list[str] = []

    def coordinated_write(dest: Path, data: bytes) -> None:
        order.append(f"start:{dest.stem}")
        if dest.stem == "p_a":
            entered_a.set()
            assert release_a.wait(timeout=5)
        real_write(dest, data)
        order.append(f"end:{dest.stem}")

    monkeypatch.setattr(proof_mod, "_write_private_bytes", coordinated_write)
    small_mp4 = MP4_HEADER + b"\x00" * 64
    small_jpg = JPEG_BYTES + b"\x00" * 60
    errors: list[BaseException] = []

    def worker_a() -> None:
        try:
            save_artifact("s1", "before", small_jpg, artifact_id="p_a", max_session_bytes=120, root=root)
        except BaseException as exc:
            errors.append(exc)

    def worker_b() -> None:
        try:
            assert entered_a.wait(timeout=5)
            save_artifact("s1", "recording", small_mp4, artifact_id="p_b", max_session_bytes=120, root=root)
        except BaseException as exc:
            errors.append(exc)

    ta = threading.Thread(target=worker_a)
    tb = threading.Thread(target=worker_b)
    ta.start()
    tb.start()
    assert entered_a.wait(timeout=5)
    # Give worker_b a chance to attempt acquiring the session lock while worker_a holds it.
    threading.Event().wait(0.05)
    release_a.set()
    ta.join(timeout=5)
    tb.join(timeout=5)
    assert not errors
    assert order == ["start:p_a", "end:p_a", "start:p_b", "end:p_b"]
    assert not (root / "s1" / "p_a.jpg").exists()
    assert (root / "s1" / "p_b.mp4").exists()

    monkeypatch.setattr(proof_mod, "_write_private_bytes", real_write)
    for _ in range(10):
        t1 = threading.Thread(target=save_artifact, args=("s2", "before", JPEG_BYTES), kwargs={"artifact_id": "p_same", "root": root})
        t2 = threading.Thread(target=save_artifact, args=("s2", "recording", small_mp4), kwargs={"artifact_id": "p_same", "root": root})
        t1.start()
        t2.start()
        t1.join(timeout=5)
        t2.join(timeout=5)
        remaining = [p.name for p in (root / "s2").iterdir() if p.stem == "p_same"]
        assert len(remaining) == 1


@pytest.mark.parametrize(
    "bad_id",
    ["", ".", "..", "../other", "a/b", "a\\b", "/tmp/evil", ".hidden", "s1..s2", "s1\x00"],
)
def test_proof_rejects_traversal_ids(tmp_path: Path, bad_id: str) -> None:
    root = tmp_path / "proof"
    proof = ProofRecord(before_id="p_ok")
    with pytest.raises(ValueError):
        delete_session(bad_id, root=root)
    with pytest.raises(ValueError):
        save_artifact(bad_id, "before", JPEG_BYTES, root=root)
    with pytest.raises(ValueError):
        save_artifact("s1", "before", JPEG_BYTES, artifact_id=bad_id, root=root)
    with pytest.raises(ValueError):
        artifact_path(bad_id, "p_ok", root=root)
    with pytest.raises(ValueError):
        artifact_path("s1", bad_id, root=root)
    with pytest.raises(ValueError):
        read_artifact(bad_id, "p_ok", root=root)
    with pytest.raises(ValueError):
        proof_summary(bad_id, proof)
    with pytest.raises(ValueError):
        proof_summary("s1", ProofRecord(before_id=bad_id))


def test_proof_delete_session_and_symlink_safety(tmp_path: Path) -> None:
    root = tmp_path / "proof"
    outside = tmp_path / "outside"
    outside.mkdir()
    victim = outside / "keep.txt"
    victim.write_text("safe")

    save_artifact("s1", "before", JPEG_BYTES, artifact_id="p_1", root=root)
    save_artifact("s2", "before", JPEG_BYTES, artifact_id="p_2", root=root)

    sym_session = root / "s_sym"
    sym_session.symlink_to(outside)
    with pytest.raises(ValueError):
        delete_session("s_sym", root=root)
    assert victim.read_text() == "safe"

    sym_file = root / "s2" / "p_sym.jpg"
    sym_file.symlink_to(victim)
    assert artifact_path("s2", "p_sym", root=root) is None
    assert read_artifact("s2", "p_sym", root=root) is None

    assert delete_session("s1", root=root) is True
    assert not (root / "s1").exists()
    assert (root / "s2" / "p_2.jpg").exists()
    assert delete_session("s1", root=root) is False


def test_folder_tree_digest_ignores_tool_folders_and_tracks_edits(tmp_path: Path) -> None:
    folder = tmp_path / "site"
    (folder / "src").mkdir(parents=True)
    (folder / ".git").mkdir()
    (folder / ".hypergravity").mkdir()
    (folder / "node_modules" / "pkg").mkdir(parents=True)
    (folder / "src" / "app.py").write_text("print('one')\n")
    (folder / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (folder / "node_modules" / "pkg" / "index.js").write_text("v1\n")
    (folder / "link.py").symlink_to(folder / "src" / "app.py")

    first = folder_tree_digest(folder)
    assert first and first == folder_tree_digest(folder)

    (folder / ".git" / "HEAD").write_text("ref: refs/heads/other\n")
    (folder / ".hypergravity" / "cache").write_text("x")
    (folder / "node_modules" / "pkg" / "index.js").write_text("v2\n")
    assert folder_tree_digest(folder) == first

    (folder / "src" / "app.py").write_text("print('two longer')\n")
    second = folder_tree_digest(folder)
    assert second != first

    (folder / "src" / "extra.py").write_text("x = 1\n")
    third = folder_tree_digest(folder)
    assert third != second


def test_proof_store_cleans_stale_tmp_files(tmp_path: Path) -> None:
    root = tmp_path / "proof"
    session_dir = root / "s1"
    session_dir.mkdir(parents=True)
    small = MP4_HEADER + b"\x00" * 100
    stale_tmp = session_dir / ".p_old.mp4.deadbeef.tmp"
    stale_tmp.write_bytes(MP4_HEADER + b"\x00" * 500)
    old_time = time.time() - 600
    os.utime(stale_tmp, (old_time, old_time))

    fresh_tmp = session_dir / ".p_live.mp4.feedface.tmp"
    fresh_tmp.write_bytes(MP4_HEADER + b"\x00" * 40)
    other_dotfile = session_dir / ".keep"
    other_dotfile.write_text("keep")

    sym_target = tmp_path / "outside.txt"
    sym_target.write_text("safe")
    sym_tmp = session_dir / ".p_sym.mp4.abcd1234.tmp"
    sym_tmp.symlink_to(sym_target)

    saved = save_artifact("s1", "recording", small, artifact_id="p_1", max_session_bytes=200, root=root)
    assert saved.pruned == ()
    assert not stale_tmp.exists()
    assert fresh_tmp.exists()
    assert other_dotfile.exists()
    assert sym_tmp.is_symlink() and sym_target.read_text() == "safe"


def test_proof_store_case_insensitive_locking_and_matching(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "proof"
    real_write = proof_mod._write_private_bytes
    entered = threading.Event()
    release = threading.Event()
    order: list[str] = []

    def ordered_write(dest: Path, data: bytes) -> None:
        order.append(f"start:{dest.parent.name}:{dest.stem}")
        if dest.stem == "p_first":
            entered.set()
            assert release.wait(timeout=5)
        real_write(dest, data)
        order.append(f"end:{dest.parent.name}:{dest.stem}")

    monkeypatch.setattr(proof_mod, "_write_private_bytes", ordered_write)
    errors: list[BaseException] = []

    def run(session_id: str, artifact_id: str) -> None:
        try:
            save_artifact(session_id, "before", JPEG_BYTES, artifact_id=artifact_id, root=root)
        except BaseException as exc:
            errors.append(exc)

    t1 = threading.Thread(target=run, args=("SessionA", "p_first"))
    t2 = threading.Thread(target=run, args=("sessiona", "p_second"))
    t1.start()
    assert entered.wait(timeout=5)
    t2.start()
    threading.Event().wait(0.05)
    release.set()
    t1.join(timeout=5)
    t2.join(timeout=5)
    assert not errors
    assert order == [
        "start:SessionA:p_first",
        "end:SessionA:p_first",
        "start:sessiona:p_second",
        "end:sessiona:p_second",
    ]
    monkeypatch.setattr(proof_mod, "_write_private_bytes", real_write)

    monkeypatch.setattr(proof_mod.sys, "platform", "darwin")
    small = JPEG_BYTES + b"\x00" * 80
    existing = save_artifact("s_case", "before", small, artifact_id="p_A", max_session_bytes=120, root=root)
    replaced = save_artifact(
        "s_case",
        "before",
        small,
        artifact_id="p_a",
        pinned_ids=("p_a",),
        max_session_bytes=120,
        root=root,
    )
    assert replaced.pruned == ()
    assert existing.path.exists()
    with pytest.raises(ValueError):
        save_artifact(
            "s_case",
            "before",
            small,
            artifact_id="p_b",
            pinned_ids=("p_a",),
            max_session_bytes=120,
            root=root,
        )
    assert existing.path.exists()
    if sys.platform != "darwin":
        assert (root / "s_case" / "p_a.jpg").exists()
