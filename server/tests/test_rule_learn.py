"""Tests for local repeated-correction detection, scrubbing, anti-nuisance rules, and previews."""

from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest

import hypergravity_server.rule_learn as rule_learn
from hypergravity_server.db import Database, utc_now
from hypergravity_server.files.hiding import Values, has_secret
from hypergravity_server.files.net import Nets, set_global_source, set_global_values
from hypergravity_server.files.spots import Refused
from hypergravity_server.instructions import rule_lines
from hypergravity_server.models import Asked, ChatMessage
from hypergravity_server.rule_learn import (
    MAX_CANDIDATE_CHARS,
    SUGGESTION_SOURCE,
    build_offer_preview,
    char_ngram_cosine,
    collect_candidates,
    dismiss_offer_never,
    enrich_suggestion_preview,
    fingerprint_for,
    is_correction_text,
    jaccard_similarity,
    normalize_correction,
    offered_today,
    patterns_match,
    scan_and_offer,
    snooze_offer,
    validate_offer_sentence,
)
from hypergravity_server.rules_file import RuleFileError, RuleSecretError, rule_hash
from hypergravity_server.rules_store import (
    WEBHOOK_GLOBAL_SOURCE,
    RuleFileConflictError,
    RulesStore,
    append_instruction_line,
)

MST = timezone(timedelta(hours=-7))


@pytest.fixture(autouse=True)
def _clean_global_sources() -> None:
    set_global_values(None)
    set_global_source(WEBHOOK_GLOBAL_SOURCE, None)
    yield
    set_global_values(None)
    set_global_source(WEBHOOK_GLOBAL_SOURCE, None)


async def _make_env(tmp_path: Path) -> tuple[Database, RulesStore, Path]:
    db = Database(tmp_path / "hypergravity.db")
    await db.init()
    store = RulesStore(db)
    await store.start()
    project = tmp_path / "harbor-api"
    project.mkdir()
    return db, store, project


async def _add_turn(
    db: Database,
    session_id: str,
    text: str,
    *,
    created_at: str,
    msg_id: str | None = None,
    asked: Asked | None = None,
    include_assistant: bool = True,
) -> None:
    if include_assistant:
        await db.add_message(
            ChatMessage(
                id=f"{session_id}-asst-{msg_id or created_at}",
                session_id=session_id,
                role="assistant",
                content="Done.",
                created_at=created_at,
            )
        )
    await db.add_message(
        ChatMessage(
            id=msg_id or f"{session_id}-user-{created_at}",
            session_id=session_id,
            role="user",
            content=text,
            asked=asked,
            created_at=created_at,
        )
    )


async def _seed_session(
    db: Database,
    session_id: str,
    project: Path,
    *,
    title: str,
    copy_dir: Path | None = None,
) -> None:
    await db.create_session(
        session_id=session_id,
        title=title,
        workspace_path=str(copy_dir or project),
        copy_of=str(project) if copy_dir is not None else None,
        model_id="local",
    )


# ------------------------------------------------------------------ normalization & clustering


def test_cue_filtering_length_and_questions() -> None:
    assert is_correction_text("Use our own Button component for actions.")
    assert is_correction_text("Don\u2019t import internal helpers here.")
    assert is_correction_text("Switch to single quotes in tests.")
    assert is_correction_text("Prefer explicit types instead of Any.")
    assert not is_correction_text("")
    assert not is_correction_text("Should we use single quotes?")
    assert not is_correction_text("Please refactor this function.")
    assert not is_correction_text("Use " + "x" * MAX_CANDIDATE_CHARS)


def test_normalization_stemming_and_polarity_separation() -> None:
    c1, t1, n1 = normalize_correction("Use `Button` components in src/ui/Button.tsx for 2 actions!")
    c2, t2, n2 = normalize_correction("Always use button component for action.")
    assert not n1 and not n2
    assert "button" in t1 and "component" in t1 and "action" in t1
    assert "src" not in t1 and "ui" not in t1 and "tsx" not in t1
    assert jaccard_similarity(t1, t2) >= 0.6
    assert patterns_match(c1, t1, n1, c2, t2, n2)

    # Opposite rules never cluster together.
    ca, ta, na = normalize_correction("Always use single quotes in tests.")
    cn, tn, nn = normalize_correction("Never use single quotes in tests.")
    assert na is False and nn is True
    assert not patterns_match(ca, ta, na, cn, tn, nn)

    # Preference contrast with "not" stays positive.
    _, _, nt = normalize_correction("Use tabs, not spaces.")
    assert nt is False

    # Paraphrased corrections match via char-3-gram cosine even when Jaccard is below 0.6.
    cp, tp, np = normalize_correction("Use custom button component styling for actions.")
    cu, tu, nu = normalize_correction("Use custom button component style for primary actions.")
    assert jaccard_similarity(tp, tu) < 0.6
    assert len(tp & tu) >= 2
    assert char_ngram_cosine(cp, cu) >= 0.72
    assert patterns_match(cp, tp, np, cu, tu, nu)

    # Cue words do not merge contradictory choices or strip "remove" polarity.
    cs, ts, ns = normalize_correction("Use single quotes in tests.")
    cd, td, nd = normalize_correction("Use double quotes in tests.")
    assert jaccard_similarity(ts, td) < 0.6
    assert not patterns_match(cs, ts, ns, cd, td, nd)
    cas, tas, nas = normalize_correction("Always use single quotes in tests.")
    cad, tad, nad = normalize_correction("Always use double quotes in tests.")
    assert not patterns_match(cas, tas, nas, cad, tad, nad)
    ck, tk, nk = normalize_correction("Keep unused imports.")
    cr, tr, nr = normalize_correction("Remove unused imports.")
    assert not patterns_match(ck, tk, nk, cr, tr, nr)

    # Redaction markers never cause unrelated messages to match.
    cr1, tr1, nr1 = normalize_correction("Keep (hidden: API_KEY) credentials rotated.")
    cr2, tr2, nr2 = normalize_correction("Keep (hidden: API_KEY) tokens valid.")
    assert "hidden" not in tr1 and "api" not in tr1 and "key" not in tr1
    assert not patterns_match(cr1, tr1, nr1, cr2, tr2, nr2)


# ------------------------------------------------------------------ detection & session rules


async def test_requires_three_distinct_sessions_and_filters_initial_or_asked_turns(tmp_path: Path) -> None:
    db, store, project = await _make_env(tmp_path)
    await _seed_session(db, "s1", project, title="Add export dialog")
    await _seed_session(db, "s2", project, title="Checkout fix")

    # Initial user prompt (no prior assistant turn), asked turn, and oversized turn are skipped.
    await _add_turn(db, "s1", "Use our own Button component for actions.", created_at="2026-12-20T10:00:00Z", include_assistant=False, msg_id="init")
    await _add_turn(db, "s1", "Use our own Button component for actions.", created_at="2026-12-20T10:05:00Z", asked=Asked(do="fix_checks"), msg_id="asked")
    await _add_turn(db, "s1", "Use our own Button component for actions. " + "word " * 60, created_at="2026-12-20T10:10:00Z", msg_id="long")
    assert await collect_candidates(db, project_path=str(project)) == []

    # Three turns in one session and two distinct sessions must not fire.
    for idx in range(3):
        await _add_turn(db, "s1", "Use our own Button component for actions.", created_at=f"2026-12-21T10:0{idx}:00Z", msg_id=f"c{idx}")
    await _add_turn(db, "s2", "Always use our own Button component for actions.", created_at="2026-12-23T10:00:00Z", msg_id="s2m")
    assert await scan_and_offer(db, store, project_path=str(project), now=datetime(2026, 12, 25, 9, 0, tzinfo=MST)) is None

    # A third distinct session triggers one offer using a line comment inside a worktree copy.
    copy_dir = tmp_path / "copy-s3"
    copy_dir.mkdir()
    await _seed_session(db, "s3", project, title="Settings", copy_dir=copy_dir)
    await db.add_line_comment(
        "s3",
        path="src/Settings.tsx",
        line=12,
        side="new",
        excerpt="<button>Save</button>",
        body="Use our own Button component for actions.",
        created_at="2026-12-25T08:00:00Z",
    )
    offer = await scan_and_offer(db, store, project_path=str(project), now=datetime(2026, 12, 25, 9, 0, tzinfo=MST))
    assert offer is not None
    assert offer["source"] == SUGGESTION_SOURCE
    assert offer["project_path"] == os.path.realpath(project)
    assert offer["target"] == "AGENTS.md"
    assert offer["exists"] is False
    assert offer["current_hash"] is None
    assert offer["sentence"] == "Use our own Button component for actions."
    assert "--- /dev/null" in offer["diff_preview"]
    assert "+++ b/AGENTS.md" in offer["diff_preview"]
    assert "+- Use our own Button component for actions." in offer["diff_preview"]
    evidence = json.loads(offer["evidence_json"])
    assert evidence["sessions"] == ["s1", "s2", "s3"]
    assert [src["kind"] for src in evidence["sources"]] == ["message", "message", "line_comment"]
    assert offer["last_offered_at"] == "2026-12-25T16:00:00Z"

    # Scanning again while pending does not duplicate the offer.
    assert await scan_and_offer(db, store, project_path=str(project), now=datetime(2026, 12, 26, 9, 0, tzinfo=MST)) is None


async def test_scrubs_user_messages_and_line_comments_with_project_values_and_nets(tmp_path: Path) -> None:
    db, store, project = await _make_env(tmp_path)
    env_secret = "amber-quartz-tiger-secret-9988"
    net_secret = "cobalt-raven-net-secret-776655"
    token_secret = "sk_live_51TestSecretValue999999"
    (project / ".env").write_text(f"API_SECRET={env_secret}\n", encoding="utf-8")

    nets = Nets()
    await nets.begin("s1", str(project))
    nets.hear("s1", {"path": ".env", "content": f"NET_TOKEN={net_secret}"})

    # Three sessions where every correction contains a secret must never store the secret or offer a redacted line.
    for idx in range(1, 4):
        sid = f"sec{idx}"
        await _seed_session(db, sid, project, title=f"Fix {env_secret} {idx}")
        await _add_turn(db, sid, f"Always pass {token_secret} for tests.", created_at=f"2026-12-2{idx}T10:00:00Z", msg_id=f"u{idx}")
    assert await scan_and_offer(db, store, project_path=str(project), nets=nets, now=datetime(2026, 12, 26, 9, 0, tzinfo=MST)) is None
    assert await store.list_suggestions(status=None) == []

    # Mixed cluster: one message and one comment carry project/net secrets, two are clean.
    await _seed_session(db, "s1", project, title=f"Export {env_secret}")
    await _seed_session(db, "s2", project, title="Checkout")
    await _seed_session(db, "s3", project, title="Settings")
    await _add_turn(db, "s1", f"Use single quotes in tests, not {net_secret}.", created_at="2026-12-21T10:00:00Z", msg_id="m1")
    await _add_turn(db, "s2", "Use single quotes in tests.", created_at="2026-12-22T10:00:00Z", msg_id="m2")
    await db.add_line_comment(
        "s3",
        path="tests/a.py",
        line=4,
        side="new",
        excerpt="",
        body=f"Always use single quotes in tests {env_secret}.",
        created_at="2026-12-23T10:00:00Z",
    )
    offer = await scan_and_offer(db, store, project_path=str(project), nets=nets, now=datetime(2026, 12, 26, 9, 0, tzinfo=MST))
    assert offer is not None
    assert offer["sentence"] == "Use single quotes in tests."
    blob = json.dumps(offer)
    assert env_secret not in blob
    assert net_secret not in blob
    assert token_secret not in blob
    assert "(hidden:" not in offer["sentence"]
    assert "(hidden:" not in offer["draft_content"]
    assert "(hidden:" not in offer["diff_preview"]
    evidence = json.loads(offer["evidence_json"])
    assert "(hidden:" not in json.dumps(evidence["pattern"])
    assert evidence["sources"][0]["title"] == "Export (hidden: API_SECRET)"
    assert not has_secret(offer["sentence"])

    # Also verify no secret leaks into rule_suggestions or rule_dismissals.
    await dismiss_offer_never(store, offer["id"])
    for row in await store.list_suggestions(status=None):
        raw = json.dumps(row)
        assert env_secret not in raw and net_secret not in raw and token_secret not in raw
    for row in await store.list_dismissals():
        raw = json.dumps(row)
        assert env_secret not in raw and net_secret not in raw and token_secret not in raw


async def test_scrubs_secrets_from_sibling_sessions_without_candidates_and_copy_env(tmp_path: Path) -> None:
    db, store, project = await _make_env(tmp_path)
    copy_dir = tmp_path / "copy-s1"
    copy_dir.mkdir()
    net_secret = "cobalt-raven-net-secret-776655"
    copy_secret = "cedar-lynx-copy-secret-443322"
    (copy_dir / ".env").write_text(f"COPY_TOKEN={copy_secret}\n", encoding="utf-8")
    (project / "AGENTS.md").write_text(f"# Rules\nNote: {net_secret}\n", encoding="utf-8")

    # s1 has only an initial prompt (no assistant turn, no comments), yet owns both secrets.
    await _seed_session(db, "s1", project, title="Initial", copy_dir=copy_dir)
    await _add_turn(db, "s1", "Set up project.", created_at="2026-12-20T10:00:00Z", include_assistant=False, msg_id="i1")
    nets = Nets()
    await nets.begin("s1", str(copy_dir), str(project))
    nets.hear("s1", {"path": ".env", "content": f"NET_TOKEN={net_secret}"})

    for idx in range(2, 5):
        await _seed_session(db, f"s{idx}", project, title=f"Work {idx}")
        await _add_turn(db, f"s{idx}", f"Always use {net_secret} in integration tests.", created_at=f"2026-12-2{idx}T10:00:00Z", msg_id=f"nm{idx}")
        await _add_turn(db, f"s{idx}", f"Always use {copy_secret} for database fixtures.", created_at=f"2026-12-2{idx}T11:00:00Z", msg_id=f"cm{idx}")

    cands = await collect_candidates(db, project_path=str(project), nets=nets)
    assert cands
    for cand in cands:
        assert net_secret not in cand.sentence
        assert copy_secret not in cand.sentence
        assert cand.had_secret is True
    assert await scan_and_offer(db, store, project_path=str(project), nets=nets, now=datetime(2026, 12, 26, 9, 0, tzinfo=MST)) is None

    # Mixed cluster where s2 holds s1's net secret while s3 and s4 are clean still produces a clean offer.
    await _seed_session(db, "m2", project, title="M2")
    await _seed_session(db, "m3", project, title="M3")
    await _seed_session(db, "m4", project, title="M4")
    await _add_turn(db, "m3", "Use structured logs in workers.", created_at="2026-12-22T12:00:00Z", msg_id="mm3")
    await _add_turn(db, "m4", "Use structured logs in workers.", created_at="2026-12-23T12:00:00Z", msg_id="mm4")
    await _add_turn(db, "m2", f"Use structured logs in workers with {net_secret}.", created_at="2026-12-24T12:00:00Z", msg_id="mm2")

    offer = await scan_and_offer(db, store, project_path=str(project), nets=nets, now=datetime(2026, 12, 26, 9, 0, tzinfo=MST))
    assert offer is not None
    assert offer["sentence"] == "Use structured logs in workers."
    assert net_secret not in json.dumps(offer)
    assert copy_secret not in json.dumps(offer)
    assert net_secret not in offer["diff_preview"]


async def test_email_redacted_to_ellipsis_is_never_offered(tmp_path: Path) -> None:
    db, store, project = await _make_env(tmp_path)
    for idx in range(1, 4):
        await _seed_session(db, f"e{idx}", project, title=f"Email {idx}")
        await _add_turn(db, f"e{idx}", "Always use dev@example.com as author.", created_at=f"2026-12-2{idx}T10:00:00Z", msg_id=f"em{idx}")
        await _add_turn(db, f"e{idx}", 'Use api_key="dev@example.com".', created_at=f"2026-12-2{idx}T11:00:00Z", msg_id=f"ek{idx}")
    assert await scan_and_offer(db, store, project_path=str(project), now=datetime(2026, 12, 26, 9, 0, tzinfo=MST)) is None
    assert await store.list_suggestions(status=None) == []


async def test_concurrent_scans_respect_daily_cap_and_binary_file_isolation(tmp_path: Path) -> None:
    db, store, proj_a = await _make_env(tmp_path)
    proj_b = tmp_path / "billing"
    proj_b.mkdir()
    proj_bad = tmp_path / "corrupt"
    proj_bad.mkdir()
    (proj_bad / "AGENTS.md").write_bytes(b"\x80\x81\x00bad")

    for idx in range(1, 4):
        await _seed_session(db, f"a{idx}", proj_a, title=f"Alpha {idx}")
        await _add_turn(db, f"a{idx}", "Use single quotes in tests.", created_at=f"2026-12-2{idx}T08:00:00Z", msg_id=f"am{idx}")
        await _seed_session(db, f"b{idx}", proj_b, title=f"Billing {idx}")
        await _add_turn(db, f"b{idx}", "Keep database queries inside repositories.", created_at=f"2026-12-2{idx}T09:00:00Z", msg_id=f"bm{idx}")
        await _seed_session(db, f"c{idx}", proj_bad, title=f"Bad {idx}")
        await _add_turn(db, f"c{idx}", "Use explicit return types on helpers.", created_at=f"2026-12-2{idx}T10:00:00Z", msg_id=f"cm{idx}")

    # Explicit scan on unreadable AGENTS.md still raises RuleFileError.
    now = datetime(2026, 12, 26, 9, 0, tzinfo=MST)
    with pytest.raises(RuleFileError):
        await scan_and_offer(db, store, project_path=str(proj_bad), now=now)

    # Concurrent cross-project scans (with separate Database/RulesStore objects) insert only 1 offer.
    db2 = Database(db.db_path)
    store2 = RulesStore(db2)
    results = await asyncio.gather(
        scan_and_offer(db, store, project_path=None, now=now),
        scan_and_offer(db2, store2, project_path=None, now=now),
    )
    created = [row for row in results if row is not None]
    assert len(created) == 1
    assert created[0]["project_path"] == os.path.realpath(proj_b)
    assert len(await store.list_suggestions(status=None)) == 1


# ------------------------------------------------------------------ anti-nuisance rules


async def test_one_offer_per_local_calendar_day_across_projects(tmp_path: Path) -> None:
    db, store, proj_a = await _make_env(tmp_path)
    proj_b = tmp_path / "billing"
    proj_b.mkdir()

    for idx in range(1, 4):
        await _seed_session(db, f"a{idx}", proj_a, title=f"Alpha {idx}")
        await _add_turn(db, f"a{idx}", "Use single quotes in tests.", created_at=f"2026-12-2{idx}T08:00:00Z", msg_id=f"am{idx}")
        await _seed_session(db, f"b{idx}", proj_b, title=f"Billing {idx}")
        await _add_turn(db, f"b{idx}", "Keep database queries inside repositories.", created_at=f"2026-12-2{idx}T09:00:00Z", msg_id=f"bm{idx}")

    # Late local evening (crosses UTC midnight into Dec 27).
    day1_evening = datetime(2026, 12, 26, 23, 30, tzinfo=MST)
    first = await scan_and_offer(db, store, nets=None, now=day1_evening)
    assert first is not None

    # 25 minutes later is still Dec 26 in local timezone -> blocked app-wide.
    still_day1 = datetime(2026, 12, 26, 23, 55, tzinfo=MST)
    assert offered_today(await store.list_suggestions(status=None), now=still_day1) is True
    assert await scan_and_offer(db, store, project_path=str(proj_b), now=still_day1) is None

    # 10 minutes later crosses local midnight into Dec 27 -> allowed even though < 24h elapsed.
    day2_morning = datetime(2026, 12, 27, 0, 5, tzinfo=MST)
    assert offered_today(await store.list_suggestions(status=None), now=day2_morning) is False
    second = await scan_and_offer(db, store, nets=None, now=day2_morning)
    assert second is not None
    assert second["project_path"] != first["project_path"]


async def test_fourteen_day_snooze_and_permanent_never_scoped_per_project(tmp_path: Path) -> None:
    db, store, proj_a = await _make_env(tmp_path)
    proj_b = tmp_path / "billing"
    proj_b.mkdir()

    for idx in range(1, 4):
        await _seed_session(db, f"a{idx}", proj_a, title=f"Alpha {idx}")
        await _add_turn(db, f"a{idx}", "Use single quotes in tests.", created_at=f"2026-12-2{idx}T08:00:00Z", msg_id=f"am{idx}")
        await _seed_session(db, f"b{idx}", proj_b, title=f"Billing {idx}")
        await _add_turn(db, f"b{idx}", "Use single quotes in tests.", created_at=f"2026-12-2{idx}T09:00:00Z", msg_id=f"bm{idx}")

    day0 = datetime(2026, 12, 26, 10, 0, tzinfo=MST)
    offer_a = await scan_and_offer(db, store, project_path=str(proj_a), now=day0)
    assert offer_a is not None

    snoozed = await snooze_offer(store, offer_a["id"], now=day0)
    assert snoozed is not None and snoozed["status"] == "snoozed"
    # Before 14 days expire, even paraphrased matches stay suppressed in proj_a.
    assert await scan_and_offer(db, store, project_path=str(proj_a), now=day0 + timedelta(days=13, hours=23)) is None
    # On day 14, the pattern becomes eligible again.
    reoffered = await scan_and_offer(db, store, project_path=str(proj_a), now=day0 + timedelta(days=14))
    assert reoffered is not None and reoffered["project_path"] == os.path.realpath(proj_a)

    # Permanent mute writes rule_dismissals with (project_path, fingerprint) and pattern_json.
    muted = await dismiss_offer_never(store, reoffered["id"], now=day0 + timedelta(days=14))
    assert muted is not None and muted["status"] == "dismissed"
    dismissal = await store.get_dismissal(os.path.realpath(proj_a), reoffered["fingerprint"])
    assert dismissal is not None and dismissal["reason"] == "never"
    pattern = json.loads(dismissal["pattern_json"])
    assert "single" in pattern["tokens"] and "quote" in pattern["tokens"]

    # Stays muted forever in proj_a, including paraphrased future matches.
    await _seed_session(db, "a4", proj_a, title="Alpha 4")
    await _add_turn(db, "a4", "Always use single quotes for tests.", created_at="2027-02-01T08:00:00Z", msg_id="am4")
    assert await scan_and_offer(db, store, project_path=str(proj_a), now=datetime(2027, 6, 1, 10, 0, tzinfo=MST)) is None

    # Same fingerprint in proj_b is unaffected.
    offer_b = await scan_and_offer(db, store, project_path=str(proj_b), now=datetime(2027, 6, 1, 10, 0, tzinfo=MST))
    assert offer_b is not None
    assert offer_b["project_path"] == os.path.realpath(proj_b)
    assert offer_b["fingerprint"] == reoffered["fingerprint"]

    # Calling snooze_offer after permanent "never" leaves both dismissal and status intact.
    kept_dismissed = await snooze_offer(store, reoffered["id"], now=datetime(2027, 6, 2, 10, 0, tzinfo=MST))
    assert kept_dismissed is not None and kept_dismissed["status"] == "dismissed"
    after_snooze = await store.get_dismissal(os.path.realpath(proj_a), reoffered["fingerprint"])
    assert after_snooze is not None and after_snooze["reason"] == "never"

    # A stale pending suggestion row for the same (project_path, fingerprint) also cannot overwrite "never".
    stale = await store.create_suggestion(
        source=SUGGESTION_SOURCE,
        project_path=os.path.realpath(proj_a),
        fingerprint=reoffered["fingerprint"],
        target="AGENTS.md",
        sentence="Use single quotes in tests.",
        draft_content="- Use single quotes in tests.",
        evidence_json={"sessions": ["a1", "a2", "a3"]},
        status="pending",
    )
    stale_res = await snooze_offer(store, stale["id"], now=datetime(2027, 6, 3, 10, 0, tzinfo=MST))
    assert stale_res is not None and stale_res["status"] == "pending"
    still_never = await store.get_dismissal(os.path.realpath(proj_a), reoffered["fingerprint"])
    assert still_never is not None and still_never["reason"] == "never"


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="Windows cannot change the time zone of one program")
def test_offered_today_uses_historical_local_offset_across_dst(monkeypatch: pytest.MonkeyPatch) -> None:
    prior = [{"last_offered_at": "2026-03-08T06:30:00Z"}]  # 2026-03-07 23:30 MST (-07:00)
    denver = ZoneInfo("America/Denver")
    assert offered_today(prior, now=datetime(2026, 3, 8, 9, 0, tzinfo=denver)) is False

    old_tz = os.environ.get("TZ")
    try:
        monkeypatch.setenv("TZ", "America/Denver")
        time.tzset()

        class _DstDatetime(datetime):
            @classmethod
            def now(cls, tz=None):  # type: ignore[override]
                instant = datetime(2026, 3, 8, 15, 0, tzinfo=timezone.utc)  # 2026-03-08 09:00 MDT (-06:00)
                return instant.astimezone(tz) if tz is not None else instant.astimezone().replace(tzinfo=None)

        monkeypatch.setattr(rule_learn, "datetime", _DstDatetime)
        assert offered_today(prior, now=None) is False
        assert offered_today(prior, now=datetime(2026, 3, 8, 9, 0)) is False
    finally:
        if old_tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = old_tz
        time.tzset()


async def test_existing_line_dedup_checks_agents_and_claude_md(tmp_path: Path) -> None:
    db, store, project = await _make_env(tmp_path)
    (project / "AGENTS.md").write_text("# Rules\n- Use single quotes in tests.\n", encoding="utf-8")
    (project / "CLAUDE.md").write_text("<!-- hidden comment only -->\n- Never commit build output.\n", encoding="utf-8")

    lines = rule_lines(str(project))
    assert "- Use single quotes in tests." in lines
    assert "- Never commit build output." in lines
    assert all("hidden comment" not in line for line in lines)

    for idx in range(1, 4):
        await _seed_session(db, f"s{idx}", project, title=f"Work {idx}")
        await _add_turn(db, f"s{idx}", "Always use single quotes for tests.", created_at=f"2026-12-2{idx}T10:00:00Z", msg_id=f"m{idx}")
        await _add_turn(db, f"s{idx}", "Never commit build output.", created_at=f"2026-12-2{idx}T11:00:00Z", msg_id=f"n{idx}")

    assert await scan_and_offer(db, store, project_path=str(project), now=datetime(2026, 12, 26, 9, 0, tzinfo=MST)) is None

    # Opposite choice ("double quotes") is not suppressed by existing "single quotes" line.
    for idx in range(1, 4):
        await _add_turn(db, f"s{idx}", "Use double quotes in tests.", created_at=f"2026-12-2{idx}T12:00:00Z", msg_id=f"d{idx}")
    opposite = await scan_and_offer(db, store, project_path=str(project), now=datetime(2026, 12, 26, 9, 0, tzinfo=MST))
    assert opposite is not None and opposite["sentence"] == "Use double quotes in tests."

    # UTF-16-LE AGENTS.md with BOM is decoded cleanly for dedup.
    utf16_proj = tmp_path / "utf16-proj"
    utf16_proj.mkdir()
    (utf16_proj / "AGENTS.md").write_bytes("- Use single quotes in tests.\n".encode("utf-16"))
    assert rule_lines(str(utf16_proj)) == ["- Use single quotes in tests."]
    for idx in range(1, 4):
        await _seed_session(db, f"u{idx}", utf16_proj, title=f"UTF16 {idx}")
        await _add_turn(db, f"u{idx}", "Use single quotes in tests.", created_at=f"2026-12-2{idx}T10:00:00Z", msg_id=f"um{idx}")
    assert await scan_and_offer(db, store, project_path=str(utf16_proj), now=datetime(2026, 12, 27, 9, 0, tzinfo=MST)) is None


# ------------------------------------------------------------------ targets, hashes, diffs, symlinks


def test_target_fallback_diff_preview_symlinks_and_secret_validation(tmp_path: Path) -> None:
    empty_proj = tmp_path / "empty"
    empty_proj.mkdir()
    created_preview = build_offer_preview(empty_proj, "- Use our own Button component.")
    assert created_preview.target == "AGENTS.md"
    assert created_preview.exists is False
    assert created_preview.current_hash is None
    assert "--- /dev/null" in created_preview.diff_preview
    assert "+- Use our own Button component." in created_preview.diff_preview

    claude_proj = tmp_path / "claude-only"
    claude_proj.mkdir()
    claude_file = claude_proj / "CLAUDE.md"
    claude_file.write_text("# Notes\nKeep helpers small.", encoding="utf-8")
    claude_hash = rule_hash(claude_file.read_bytes())
    claude_preview = build_offer_preview(claude_proj, "- Run pytest before merging.")
    assert claude_preview.target == "CLAUDE.md"
    assert claude_preview.exists is True
    assert claude_preview.current_hash == claude_hash
    assert "--- a/CLAUDE.md" in claude_preview.diff_preview
    assert " Keep helpers small." in claude_preview.diff_preview
    assert "+- Run pytest before merging." in claude_preview.diff_preview

    # AGENTS.md wins when both exist.
    both_proj = tmp_path / "both"
    both_proj.mkdir()
    (both_proj / "CLAUDE.md").write_text("Claude rule.\n", encoding="utf-8")
    agents_file = both_proj / "AGENTS.md"
    agents_file.write_text("Shared rule.\n", encoding="utf-8")
    both_preview = build_offer_preview(both_proj, "- New shared rule.")
    assert both_preview.target == "AGENTS.md"
    assert both_preview.current_hash == rule_hash(agents_file.read_bytes())

    # Enrich matches suggestion row and reflects disk changes.
    row = {
        "id": "s-1",
        "project_path": str(both_proj),
        "target": "AGENTS.md",
        "sentence": "New shared rule.",
        "draft_content": "- New shared rule.",
    }
    enriched = enrich_suggestion_preview(row)
    assert enriched["current_hash"] == both_preview.current_hash
    written = append_instruction_line(both_proj, "- New shared rule.", expected_hash=enriched["current_hash"])
    assert written.rel_path == "AGENTS.md"
    with pytest.raises(RuleFileConflictError):
        append_instruction_line(both_proj, "- Stale.", expected_hash=enriched["current_hash"])

    # Symlink AGENTS.md is blocked and skipped by rule_lines.
    outside = tmp_path / "outside.md"
    outside.write_text("Outside rule.\n", encoding="utf-8")
    sym_proj = tmp_path / "sym"
    sym_proj.mkdir()
    (sym_proj / "AGENTS.md").symlink_to(outside)
    assert rule_lines(str(sym_proj)) == []
    with pytest.raises(Refused) as exc_sym:
        build_offer_preview(sym_proj, "- No.")
    assert exc_sym.value.status == 403

    # .git target is rejected.
    with pytest.raises(RuleFileError):
        build_offer_preview(both_proj, "- No.", target=".git/AGENTS.md")

    # Secret-shaped sentences are rejected without masking to "...".
    proj_vals = Values()
    proj_vals.learn(".env", "DB_PASS=obsidian-river-secret-42")
    with pytest.raises(RuleSecretError):
        validate_offer_sentence("Use obsidian-river-secret-42 locally.", extra_values=proj_vals)
    with pytest.raises(RuleSecretError):
        validate_offer_sentence("Use sk_live_51SecretValue999999.")
    assert validate_offer_sentence("Use our own Button component.") == "Use our own Button component."
    assert fingerprint_for("button component use", negated=False) != fingerprint_for("button component use", negated=True)


async def test_finished_turn_offers_a_local_rule_without_writing(tmp_path: Path) -> None:
    from tests.test_workers_api import _make_app

    app, cfg = _make_app(tmp_path)
    project = tmp_path / "project"
    project.mkdir()
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
        base_url="http://mac", headers={"Authorization": f"Bearer {cfg.token}"},
    ) as client:
        db = app.state.db
        keeper = app.state.work
        seen = asyncio.Event()
        original = app.state.events.rule_offer_updated

        async def observe(suggestion: dict[str, object]) -> None:
            assert suggestion["diff_preview"] and suggestion["target_file"]
            await original(suggestion)
            seen.set()

        app.state.events.rule_offer_updated = observe
        for sid in ("one", "two", "three"):
            await _seed_session(db, sid, project, title=sid)
            await _add_turn(db, sid, "Use our own Button component for actions.", created_at=utc_now())
        session = await db.get_session("three")
        assert session
        await keeper.created(session)
        await keeper.before_message(session, begins_run=True)
        keeper.hear(session.id, {"type": "status", "state": "idle", "last_run": {"outcome": "completed"}})
        await asyncio.wait_for(seen.wait(), 5)
        response = await client.get("/api/rules/suggestions", params={"path": str(project)})
        offers = response.json()["suggestions"]
        assert len(offers) == 1 and offers[0]["source"] == "correction"
        assert "Button" in offers[0]["sentence"]
        assert not (project / "AGENTS.md").exists()
