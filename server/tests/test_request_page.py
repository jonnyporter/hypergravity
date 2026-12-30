"""Tests for self-contained pull request review pages built from true session facts."""

from __future__ import annotations

import base64
import builtins
import hashlib
import json
import os
import re
import stat
import sys
import threading
import time
import unicodedata
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from office import client, git, make_repo, own_surroundings  # noqa: F401
from test_rights import _with_scope

from hypergravity_server import i18n, request_page, words
from hypergravity_server.asked.judge import Changed
from hypergravity_server.asked.pack import files_mark, said_in, words_mark
from hypergravity_server.asked.types import AskedCheck, AskedPoint
from hypergravity_server.files.hiding import looks_secret
from hypergravity_server.models import ChatMessage, WorkRequest
from hypergravity_server.preview.proof import save_artifact
from hypergravity_server.work import (
    ChangeReview,
    CheckResult,
    Facts,
    GuardFinding,
    ProofRecord,
    ReadFirst,
    ReadPlace,
    ReadTouch,
    ReviewNote,
)
from hypergravity_server.work_api import _asked_of_app
from hypergravity_server.work_review import _ephemeral_tree

_FACTS_RE = re.compile(r'<script type="application/json" id="facts">(.*?)</script>', re.DOTALL)
_STYLE_RE = re.compile(r"<style>(.*?)</style>", re.DOTALL)
_SCRIPT_RE = re.compile(r"<script>(.*?)</script>", re.DOTALL)

_MINI_PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)
_MINI_JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"


def _create_session(client: TestClient, workspace: Path, *, title: str = "Fix page facts") -> str:
    reply = client.post(
        "/api/sessions",
        json={
            "workspace_path": str(workspace),
            "agent_id": "local",
            "model_id": "default",
            "title": title,
        },
    )
    assert reply.status_code == 200, reply.text
    return str(reply.json()["id"])


def _extract_facts(html: str) -> dict[str, Any]:
    matches = _FACTS_RE.findall(html)
    assert len(matches) == 1
    parsed = json.loads(matches[0])
    assert isinstance(parsed, dict)
    return parsed


def _sha256_b64(text: str) -> str:
    return base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode("ascii")


def test_page_files_new_changed_renamed_deleted_and_picture(client: TestClient, tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "plums")
    (repo / "src").mkdir()
    (repo / "tests").mkdir()
    (repo / "src" / "calc.py").write_text("def total(items):\n    return sum(items)\n")
    (repo / "src" / "old_name.py").write_text(
        "def helper(x):\n    a = x + 1\n    b = a * 2\n    c = b - 3\n    return c\n"
    )
    (repo / "obsolete.py").write_text("ONE = 1\nTWO = 2\nTHREE = 3\n")
    (repo / "tests" / "test_calc.py").write_text("def test_total():\n    assert True\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Base code")
    git(repo, "checkout", "-qb", "feat/review-page")

    # New, changed, renamed, deleted, test, and picture files.
    (repo / "src" / "extra.py").write_text("def greet(name):\n    text = f'hi {name}'\n    return text\n")
    (repo / "src" / "calc.py").write_text(
        "def total(items):\n    clean = [x for x in items if x > 0]\n    return sum(clean)\n"
    )
    (repo / "src" / "old_name.py").unlink()
    (repo / "src" / "new_name.py").write_text(
        "def helper(x):\n    a = x + 1\n    b = a * 2\n    c = b - 3\n    return c + 1\n"
    )
    (repo / "obsolete.py").unlink()
    (repo / "tests" / "test_calc.py").write_text("def test_total():\n    assert 1 + 1 == 2\n")
    (repo / "assets").mkdir()
    (repo / "assets" / "badge.png").write_bytes(_MINI_PNG)

    sid = _create_session(client, repo, title="Review page data")
    resp = client.get(f"/api/sessions/{sid}/page")

    assert resp.status_code == 200
    assert resp.headers["content-type"] == "text/html; charset=utf-8"
    assert resp.headers["cache-control"] == "no-store"
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["content-security-policy"] == request_page.content_security_policy()
    assert resp.headers["content-disposition"] == 'inline; filename="plums-feat-review-page.html"'

    facts = _extract_facts(resp.text)
    assert facts["project"] == "plums"
    assert facts["branch"] == "feat/review-page"
    assert facts["into"] == "main"
    assert facts["request"] is None
    assert facts["story"] == []

    by_path = {item["path"]: item for item in facts["files"]}
    assert set(by_path) == {
        "src/extra.py",
        "src/calc.py",
        "src/new_name.py",
        "obsolete.py",
        "tests/test_calc.py",
        "assets/badge.png",
    }

    added_file = by_path["src/extra.py"]
    assert added_file["kind"] == "added"
    assert added_file["what"] == "code"
    assert added_file["added"] == 3 and added_file["removed"] == 0
    assert added_file["folded"] is False
    assert added_file["hunks"][0]["old"] == 0 and added_file["hunks"][0]["new"] == 1
    assert [sign for sign, _ in added_file["hunks"][0]["lines"]] == ["+", "+", "+"]

    changed_file = by_path["src/calc.py"]
    assert changed_file["kind"] == "changed"
    assert changed_file["what"] == "code"
    assert changed_file["added"] == 2 and changed_file["removed"] == 1
    assert changed_file["hunks"][0]["old"] == 1 and changed_file["hunks"][0]["new"] == 1
    assert changed_file["hunks"][0]["lines"] == [
        [" ", "def total(items):"],
        ["-", "    return sum(items)"],
        ["+", "    clean = [x for x in items if x > 0]"],
        ["+", "    return sum(clean)"],
    ]

    renamed_file = by_path["src/new_name.py"]
    assert renamed_file["kind"] == "renamed"
    assert renamed_file["old_path"] == "src/old_name.py"
    assert renamed_file["what"] == "code"
    assert renamed_file["added"] == 1 and renamed_file["removed"] == 1
    assert any(sign == "-" and "return c" in line for sign, line in renamed_file["hunks"][0]["lines"])
    assert any(sign == "+" and "return c + 1" in line for sign, line in renamed_file["hunks"][0]["lines"])

    deleted_file = by_path["obsolete.py"]
    assert deleted_file["kind"] == "removed"
    assert deleted_file["added"] == 0 and deleted_file["removed"] == 3
    assert deleted_file["hunks"][0]["old"] == 1 and deleted_file["hunks"][0]["new"] == 0
    assert [sign for sign, _ in deleted_file["hunks"][0]["lines"]] == ["-", "-", "-"]

    assert by_path["tests/test_calc.py"]["what"] == "test"

    picture = by_path["assets/badge.png"]
    assert picture["kind"] == "added"
    assert picture["what"] == "picture"
    assert picture["folded"] is True
    assert picture["folded_reason"] == "not_text"
    assert picture["hunks"] == []
    assert picture["added"] == 0 and picture["removed"] == 0

    hunk_added = sum(1 for f in facts["files"] for h in f["hunks"] for sign, _ in h["lines"] if sign == "+")
    hunk_removed = sum(1 for f in facts["files"] for h in f["hunks"] for sign, _ in h["lines"] if sign == "-")
    assert sum(f["added"] for f in facts["files"]) == hunk_added
    assert sum(f["removed"] for f in facts["files"]) == hunk_removed
    assert facts["first"]


def test_page_signals_arrive_and_empty_when_absent(client: TestClient, tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "signals")
    (repo / "app.py").write_text("def run():\n    return 1\n")
    (repo / "test_app.py").write_text("def test_run():\n    assert run() == 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Add app")
    (repo / "app.py").write_text("def run():\n    return 2\n")

    sid = _create_session(client, repo, title="Signal checks")
    app = client.app  # type: ignore[attr-defined]
    assert client.portal is not None
    record = app.state.work.record_of(sid)
    assert record is not None
    record.root = str(repo)
    record.touched = ["app.py"]

    # Everything absent starts empty or null.
    empty_resp = client.get(f"/api/sessions/{sid}/page")
    assert empty_resp.status_code == 200
    empty_facts = _extract_facts(empty_resp.text)
    assert empty_facts["checks"] == []
    assert empty_facts["tests"] == []
    assert empty_facts["notes"] == []
    assert empty_facts["asked"] == []
    assert empty_facts["looks"] == []
    assert empty_facts["request"] is None

    # Populate checks, guard findings, review notes, open comment, asked, proof, and request.
    tree = client.portal.call(_ephemeral_tree, str(repo))
    assert tree is not None
    record.facts = Facts(
        branch="main",
        target="main",
        tree=tree,
        results=[
            CheckResult(
                check="pytest",
                name="pytest",
                state="passed",
                is_counted=True,
                passed=12,
                failed=0,
                skipped=1,
                seconds=1.44,
                tree=tree,
            )
        ],
    )
    record.guard_tree = tree
    record.guard_findings = [
        GuardFinding(
            id="g1",
            path="test_app.py",
            name="test_run",
            kind="always_true",
            clear=True,
            before="assert run() == 1",
            after="assert True",
            before_line=2,
            after_line=2,
        )
    ]
    record.review = ChangeReview(
        state="done",
        tree=tree,
        summary="Tightened return value.",
        notes=[ReviewNote(path="app.py", line=2, kind="risk", text="Check callers.")],
    )
    client.portal.call(
        lambda: app.state.db.add_line_comment(
            sid,
            path="app.py",
            line=2,
            side="new",
            excerpt="return 2",
            body="Should this return 3?",
        )
    )
    record.request = WorkRequest(number=42, url="https://github.com/me/signals/pull/42", state="open")

    for msg in (
        ChatMessage(id=f"{sid}-u", session_id=sid, role="user", content="Return 2 from run.", created_at="2026-12-27T10:00:00+00:00"),
        ChatMessage(id=f"{sid}-a", session_id=sid, role="assistant", content="Done.", created_at="2026-12-27T10:00:01+00:00"),
    ):
        client.portal.call(app.state.db.add_message, msg)
    session_obj = client.portal.call(app.state.db.get_session, sid)
    assert session_obj is not None
    material, _, _, _ = client.portal.call(_asked_of_app(app).gather, session_obj)
    record.asked = AskedCheck(
        state="done",
        files_mark=files_mark(material.changes, material.reply),
        words_mark=words_mark(material.said),
        points=[
            AskedPoint(id="p1", quote="Return 2 from run.", answer="done", note="Updated app.py.", path="app.py", line=2),
            AskedPoint(id="p2", quote="Set aside item", answer="missing", set_aside=True),
        ],
    )

    before_saved = save_artifact(sid, "before", _MINI_JPEG)
    after_saved = save_artifact(sid, "after", _MINI_JPEG)
    record.proof = ProofRecord(
        before_id=before_saved.artifact_id,
        after_id=after_saved.artifact_id,
        before_tree=tree,
        after_tree=tree,
        source="http://localhost:3000",
        size="1280x800",
        had_sign_in=False,
    )

    full_resp = client.get(f"/api/sessions/{sid}/page")
    assert full_resp.status_code == 200
    facts = _extract_facts(full_resp.text)

    assert facts["about"] == "Tightened return value."
    assert facts["checks"] == [
        {
            "name": "pytest",
            "state": "passed",
            "passed": 12,
            "failed": 0,
            "skipped": 1,
            "seconds": 1.4,
            "first_failure": None,
        }
    ]
    assert facts["tests"] == [
        {
            "path": "test_app.py",
            "name": "test_run",
            "kind": "weaker",
            "before": "assert run() == 1",
            "after": "assert True",
            "line": 2,
        }
    ]
    assert facts["notes"] == [
        {"path": "app.py", "line": 2, "kind": "risk", "text": "Check callers."},
        {"path": "app.py", "line": 2, "kind": "question", "text": "Should this return 3?"},
    ]
    assert facts["asked"] == [
        {"quote": "Return 2 from run.", "answer": "done", "note": "Updated app.py.", "path": "app.py", "line": 2}
    ]
    assert facts["request"] == {
        "number": 42,
        "url": "https://github.com/me/signals/pull/42",
        "host": "GitHub",
        "state": "open",
    }
    assert len(facts["looks"]) == 1
    look = facts["looks"][0]
    assert look["before"].startswith("data:image/jpeg;base64,")
    assert look["after"].startswith("data:image/jpeg;base64,")
    assert base64.b64decode(look["before"].split(",", 1)[1]) == _MINI_JPEG
    assert base64.b64decode(look["after"].split(",", 1)[1]) == _MINI_JPEG

    # Proof captured during sign-in never leaves the Mac.
    record.proof.had_sign_in = True
    assert _extract_facts(client.get(f"/api/sessions/{sid}/page").text)["looks"] == []

    # Combined proof pictures above 6 MB keep only the newest (`after`).
    big_before = save_artifact(sid, "before", _MINI_JPEG + b"\x00" * 3_000_000)
    big_after = save_artifact(sid, "after", _MINI_JPEG + b"\x00" * 3_000_000)
    record.proof.before_id = big_before.artifact_id
    record.proof.after_id = big_after.artifact_id
    record.proof.had_sign_in = False
    capped = _extract_facts(client.get(f"/api/sessions/{sid}/page").text)["looks"]
    assert len(capped) == 1
    assert capped[0]["after"] is not None
    assert capped[0]["before"] is None

    # Editing the file makes the previous `asked` check stale so it disappears.
    (repo / "app.py").write_text("def run():\n    return 3\n")
    stale_facts = _extract_facts(client.get(f"/api/sessions/{sid}/page").text)
    assert stale_facts["asked"] == []


def test_page_escapes_script_markers_unicode_separators_and_special_filenames(
    client: TestClient, tmp_path: Path
) -> None:
    repo = make_repo(tmp_path / "escape")
    # Windows has no names with a quote or angle brackets in them.
    tricky_name = "weird'file&lt;tag.py" if sys.platform == "win32" else 'weird"file<tag>.py'
    tricky_lines = [
        'payload = "</script><script>alert(1)</script>"',
        'marker = "__FACTS__"',
        'sep = "before\u2028middle\u2029after"',
    ]
    (repo / tricky_name).write_text("\n".join(tricky_lines) + "\n", encoding="utf-8")

    sid = _create_session(client, repo, title='Title </script> "__FACTS__" a\u2028b')
    resp = client.get(f"/api/sessions/{sid}/page")
    assert resp.status_code == 200

    html = resp.text
    assert len(re.findall(r'<script type="application/json" id="facts">', html)) == 1
    assert "</script><script>alert(1)</script>" not in html
    assert "\u2028" not in html
    assert "\u2029" not in html

    facts = _extract_facts(html)
    assert facts["title"] == 'Title </script> "__FACTS__" a\u2028b'
    by_path = {item["path"]: item for item in facts["files"]}
    assert tricky_name in by_path
    returned_lines = [text for hunk in by_path[tricky_name]["hunks"] for _, text in hunk["lines"]]
    assert returned_lines == tricky_lines


def test_page_scrubs_secrets_and_hides_env_lines(client: TestClient, tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "secrets")
    env_token = "my-super-secret-env-value-99887766"
    stripe_key = "sk_" + "live_" + "9876543210abcdef" * 2
    inline_gh = "ghp_" + "1234567890" * 3 + "abcdef"
    (repo / ".env").write_text(f"STRIPE_SECRET={stripe_key}\nDB_TOKEN={env_token}\n")
    (repo / "service.py").write_text(
        f'TOKEN = "{env_token}"\nGITHUB = "{inline_gh}"\n'
    )

    sid = _create_session(client, repo, title="Keep keys on Mac")
    resp = client.get(f"/api/sessions/{sid}/page")
    assert resp.status_code == 200

    html = resp.text
    assert stripe_key not in html
    assert env_token not in html
    assert inline_gh not in html

    facts = _extract_facts(html)
    by_path = {item["path"]: item for item in facts["files"]}
    assert ".env" in by_path
    env_file = by_path[".env"]
    assert env_file["hunks"] == []
    assert env_file["folded"] is True
    assert env_file["folded_reason"] == "secret"
    assert env_file["added"] == 0 and env_file["removed"] == 0
    assert env_file["what"] == "settings"

    assert "service.py" in by_path
    assert by_path["service.py"]["hunks"]


def test_page_caps_25000_changed_lines_under_three_seconds(client: TestClient, tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "large")
    body = "".join(f"value_{i:04d} = {i}\n" for i in range(1000))
    for idx in range(25):
        (repo / f"mod_{idx:02d}.py").write_text(body)

    sid = _create_session(client, repo, title="Large change")
    started = time.monotonic()
    resp = client.get(f"/api/sessions/{sid}/page")
    elapsed = time.monotonic() - started

    assert resp.status_code == 200
    assert elapsed < 3.0, f"Page generation took {elapsed:.2f}s"

    facts = _extract_facts(resp.text)
    assert len(facts["files"]) == 25
    assert sum(item["added"] for item in facts["files"]) == 25_000

    total_hunk_lines = sum(len(hunk["lines"]) for item in facts["files"] for hunk in item["hunks"])
    assert 0 < total_hunk_lines <= request_page.MAX_LINES

    folded = [item for item in facts["files"] if item["folded"]]
    assert len(folded) >= 5
    for item in folded:
        assert item["folded_reason"] == "limit"
        assert item["hunks"] == []
        assert item["added"] == 1000

    assert "folded_limit_one" in facts["words"]
    assert "folded_limit_other" in facts["words"]
    assert "folded_limit" in facts["words"]
    template_only = _FACTS_RE.sub("", resp.text)
    assert 'limit: "folded_limit"' in template_only
    assert 'foldedReasonCode === "limit"' in template_only
    assert '"folded_limit_one"' in template_only
    assert '"folded_limit_other"' in template_only


def test_page_csp_hashes_and_no_external_or_inline_handlers(client: TestClient, tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "policy")
    (repo / "a.txt").write_text("changed\n")
    sid = _create_session(client, repo, title="CSP check")

    resp = client.get(f"/api/sessions/{sid}/page")
    assert resp.status_code == 200
    html = resp.text

    header_csp = resp.headers["content-security-policy"]
    head_first = re.search(r"<head>\s*(<[^>]+>)", html)
    assert head_first is not None
    first_tag = head_first.group(1)
    assert 'http-equiv="Content-Security-Policy"' in first_tag
    meta_content = re.search(r'content="([^"]+)"', first_tag)
    assert meta_content is not None
    assert meta_content.group(1) == header_csp

    styles = _STYLE_RE.findall(html)
    scripts = _SCRIPT_RE.findall(html)
    assert len(styles) == 1 and len(scripts) == 1
    expected_csp = (
        "default-src 'none'; "
        "img-src data:; "
        f"style-src 'sha256-{_sha256_b64(styles[0])}'; "
        f"script-src 'sha256-{_sha256_b64(scripts[0])}'; "
        "base-uri 'none'; "
        "form-action 'none'"
    )
    assert header_csp == expected_csp

    without_facts = _FACTS_RE.sub("", html)
    markup_only = _SCRIPT_RE.sub("", _STYLE_RE.sub("", without_facts))
    assert not re.search(r"https?:", markup_only, re.IGNORECASE)
    assert not re.search(r"https?:", styles[0], re.IGNORECASE)
    assert not re.search(r"""(?:src|href)\s*=\s*["']?https?:|url\(\s*["']?https?:""", without_facts, re.IGNORECASE)
    assert not re.search(r"\bon[a-z]+\s*=", markup_only, re.IGNORECASE)
    assert not re.search(r"\bstyle\s*=", markup_only, re.IGNORECASE)
    assert not re.search(r"""setAttribute\(\s*["'](?:style|on[a-z]+)["']""", scripts[0], re.IGNORECASE)


def test_page_has_no_default_words_and_every_word_exists(monkeypatch: pytest.MonkeyPatch) -> None:
    template_path = Path(request_page.__file__).with_name("pages") / "request.html"
    html = template_path.read_text(encoding="utf-8")
    assert "DEFAULT_WORDS" not in html

    used: set[str] = set()
    used.update(re.findall(r'\bt\(\s*"([a-z0-9_]+)"', html))
    used.update(re.findall(r'\bt\([^,)]*\|\|\s*"([a-z0-9_]+)"', html))
    for one, other in re.findall(r'\bplural\(\s*[^,]+,\s*"([a-z0-9_]+)"\s*,\s*"([a-z0-9_]+)"', html):
        used.add(one)
        used.add(other)
    used.update(re.findall(r':\s*"((?:kind|what|check|answer|test|note|touch|folded)_[a-z0-9_]+)"', html))
    used.update({"state_open", "state_merged", "state_closed"})
    assert {"test_weaker", "test_removed", "test_skipped"} <= used

    page_words = words.page_words()
    missing = sorted(key for key in used if not page_words.get(key))
    assert not missing, missing

    catalog = i18n.catalog("en")
    for key, text in page_words.items():
        assert catalog.get(f"page.{key}") == text

    # Placeholder words remain intact when switched to another language.
    fake = {f"page.{key}": f"[{text}]" for key, text in page_words.items()}
    monkeypatch.setattr(i18n, "catalog", lambda lang: catalog if lang == "en" else fake)
    with i18n.locale("de"):
        translated = words.page_words()
        assert translated["file_other"] == "[{n} files]"
        assert translated["clear_search"] == "[Clear]"


def test_page_rights_404_and_409_when_unchanged(client: TestClient, tmp_path: Path) -> None:
    assert client.get("/api/sessions/missing-session/page").status_code == 404

    repo = make_repo(tmp_path / "rights")
    sid = _create_session(client, repo, title="Clean repo")

    unchanged = client.get(f"/api/sessions/{sid}/page")
    assert unchanged.status_code == 409
    assert unchanged.json() == {"detail": str(words.PAGE_NO_CHANGES)}

    (repo / "a.txt").write_text("now changed\n")
    assert client.get(f"/api/sessions/{sid}/page").status_code == 200

    app = client.app  # type: ignore[attr-defined]
    assert client.portal is not None

    async def call_as(extra_scope: dict[str, Any], headers: dict[str, str] | None = None) -> int:
        wrapped = _with_scope(app, extra_scope)
        transport = httpx.ASGITransport(app=wrapped, client=("127.0.0.1", 50000))
        async with httpx.AsyncClient(transport=transport, base_url="http://mac") as caller:
            reply = await caller.get(f"/api/sessions/{sid}/page", headers=headers or {})
            return reply.status_code

    assert client.portal.call(call_as, {"guest": "g1"}, dict(client.headers)) == 403
    assert client.portal.call(call_as, {"phone": "unpaired", "rights": "look"}) == 403


def test_page_shared_folder_ownership_and_nfd_paths(client: TestClient, tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "shared")
    (repo / "other.py").write_text("OTHER = 1\n")

    sid = _create_session(client, repo, title="Shared folder")
    app = client.app  # type: ignore[attr-defined]
    record = app.state.work.record_of(sid)
    assert record is not None
    record.root = str(repo)
    record.touched = []

    # An empty touched list in a tracked shared folder must never leak another session's edits.
    empty = client.get(f"/api/sessions/{sid}/page")
    assert empty.status_code == 409
    assert empty.json() == {"detail": str(words.PAGE_NO_CHANGES)}

    # NFC ownership records must still match NFD filenames returned by Git on macOS.
    git(repo, "config", "core.precomposeUnicode", "false")
    nfd_name = unicodedata.normalize("NFD", "caf\u00e9.py")
    nfc_name = unicodedata.normalize("NFC", "caf\u00e9.py")
    (repo / nfd_name).write_text("COFFEE = True\n")
    record.touched = [nfc_name]

    resp = client.get(f"/api/sessions/{sid}/page")
    assert resp.status_code == 200
    facts = _extract_facts(resp.text)
    assert [unicodedata.normalize("NFC", item["path"]) for item in facts["files"]] == [nfc_name]
    assert facts["files"][0]["hunks"]


def test_page_ignores_git_diff_prefix_config(client: TestClient, tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "prefix")
    (repo / "src").mkdir()
    (repo / "src" / "calc.py").write_text("def total(items):\n    return sum(items)\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Add calc")
    (repo / "src" / "calc.py").write_text(
        "def total(items):\n    clean = [x for x in items if x > 0]\n    return sum(clean)\n"
    )
    sid = _create_session(client, repo, title="Prefix config")

    for key in ("diff.mnemonicPrefix", "diff.noprefix"):
        git(repo, "config", key, "true")
        resp = client.get(f"/api/sessions/{sid}/page")
        assert resp.status_code == 200
        facts = _extract_facts(resp.text)
        by_path = {item["path"]: item for item in facts["files"]}
        calc = by_path["src/calc.py"]
        assert calc["added"] == 2 and calc["removed"] == 1
        assert calc["hunks"] and calc["hunks"][0]["lines"]
        git(repo, "config", "--unset", key)


def test_page_is_strictly_read_only_for_git_exclude_and_db(client: TestClient, tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "readonly")
    (repo / "app.py").write_text("def run():\n    return 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Add app")
    (repo / "app.py").write_text("def run():\n    return 2\n")
    secret_val = "sk_" + "live_" + "readonly9876543210abcdef"
    (repo / ".env").write_text(f"API_KEY={secret_val}\n")

    sid = _create_session(client, repo, title="Read only")
    app = client.app  # type: ignore[attr-defined]
    assert client.portal is not None
    record = app.state.work.record_of(sid)
    assert record is not None

    for msg in (
        ChatMessage(id=f"{sid}-u", session_id=sid, role="user", content="Return 2.", created_at="2026-12-27T10:00:00+00:00"),
        ChatMessage(id=f"{sid}-a", session_id=sid, role="assistant", content="Done.", created_at="2026-12-27T10:00:01+00:00"),
    ):
        client.portal.call(app.state.db.add_message, msg)

    session_obj = client.portal.call(app.state.db.get_session, sid)
    assert session_obj is not None
    record.root = str(repo)
    record.touched = ["app.py"]
    record.is_copy = True
    record.start = git(repo, "rev-parse", "HEAD")
    tree = client.portal.call(_ephemeral_tree, str(repo))
    assert tree is not None
    record.facts = Facts(branch="main", target="main", tree=tree, base=record.start)

    # Seed `asked` without calling `WorkAsked.gather` so `nets.knows(sid)` starts False.
    messages = client.portal.call(app.state.db.list_messages, sid)
    scrub = client.portal.call(request_page._build_scrubber, session_obj, record, app.state.agent)
    raw_changes = client.portal.call(_asked_of_app(app)._changes, session_obj, record, messages)
    clean_changes = [
        Changed(c.path, c.status, scrub(c.text), c.binary, c.lines)
        for c in raw_changes
        if not looks_secret(c.path)
    ]
    said = said_in(messages, record.agreed, scrub)
    record.asked = AskedCheck(
        state="done",
        files_mark=files_mark(clean_changes, "Done."),
        words_mark=words_mark(said),
        points=[AskedPoint(id="p1", quote="Return 2.", answer="done", note="Done.", path="app.py", line=2)],
    )

    exclude_file = repo / ".git" / "info" / "exclude"
    before_exclude = exclude_file.read_text(encoding="utf-8") if exclude_file.exists() else None
    before_work = client.portal.call(app.state.db.load_work)
    assert not app.state.agent.nets.knows(sid)

    for _ in range(2):
        resp = client.get(f"/api/sessions/{sid}/page")
        assert resp.status_code == 200
        assert secret_val not in resp.text
        facts = _extract_facts(resp.text)
        by_path = {item["path"]: item for item in facts["files"]}
        assert ".env" in by_path
        assert by_path[".env"]["folded_reason"] == "secret"
        assert by_path[".env"]["hunks"] == []
        assert len(facts["asked"]) == 1

    after_exclude = exclude_file.read_text(encoding="utf-8") if exclude_file.exists() else None
    assert after_exclude == before_exclude
    assert not app.state.agent.nets.knows(sid)
    assert record.read_first is None
    assert client.portal.call(app.state.db.load_work) == before_work


def test_page_omits_stale_signals_when_tree_unverified_or_empty(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "stale")
    (repo / "app.py").write_text("def run():\n    return 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Add app")
    (repo / "app.py").write_text("def run():\n    return 2\n")

    sid = _create_session(client, repo, title="Stale check")
    app = client.app  # type: ignore[attr-defined]
    assert client.portal is not None
    record = app.state.work.record_of(sid)
    assert record is not None

    tree_old = "a" * 40
    record.facts = Facts(
        branch="main",
        target="main",
        tree=tree_old,
        results=[CheckResult(check="pytest", name="pytest", state="passed", passed=3, tree=tree_old)],
    )
    record.guard_tree = tree_old
    record.guard_findings = [
        GuardFinding(id="g1", path="test_app.py", name="test_run", kind="always_true", clear=True, after_line=2)
    ]
    record.review = ChangeReview(
        state="done",
        tree=tree_old,
        summary="Old summary.",
        notes=[ReviewNote(path="app.py", line=2, kind="risk", text="Old note.")],
    )
    record.read_first = ReadFirst(
        tree=tree_old,
        places=[ReadPlace(path="app.py", first=2, last=2, reason="Stale cached reason", weight=10)],
    )
    app.state.work.live(sid).is_stale = False

    async def no_tree(_: str) -> None:
        return None

    with monkeypatch.context() as patch:
        patch.setattr(request_page, "_ephemeral_tree", no_tree)
        resp = client.get(f"/api/sessions/{sid}/page")
        assert resp.status_code == 200
        facts = _extract_facts(resp.text)
        assert facts["checks"] == []
        assert facts["tests"] == []
        assert facts["about"] == ""
        assert facts["notes"] == []
        assert facts["first"] == []
        assert facts["touches"] == []

    # Empty stored trees also fail closed when `current_tree` is known.
    record.facts.tree = None
    record.guard_tree = ""
    record.review.tree = ""
    record.read_first.tree = ""
    resp = client.get(f"/api/sessions/{sid}/page")
    assert resp.status_code == 200
    facts = _extract_facts(resp.text)
    assert facts["checks"] == []
    assert facts["tests"] == []
    assert facts["about"] == ""
    assert facts["notes"] == []
    assert all(place["reason"] != "Stale cached reason" for place in facts["first"])


def test_page_renamed_file_folds_moved_lines_in_read_first(client: TestClient, tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "rename_rf")
    (repo / "src").mkdir()
    original_lines = [
        "def authenticate(token):",
        "    if not token:",
        "        return False",
        *[f"    step_{i:02d} = {i}" for i in range(4, 50)],
        "    return step_49 + 1",
    ]
    (repo / "src" / "old_name.py").write_text("\n".join(original_lines) + "\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Add module")

    (repo / "src" / "old_name.py").unlink()
    updated_lines = [*original_lines[:-1], "    return step_49 + 2"]
    (repo / "src" / "new_name.py").write_text("\n".join(updated_lines) + "\n")

    sid = _create_session(client, repo, title="Renamed read_first")
    resp = client.get(f"/api/sessions/{sid}/page")
    assert resp.status_code == 200
    facts = _extract_facts(resp.text)

    by_path = {item["path"]: item for item in facts["files"]}
    renamed = by_path["src/new_name.py"]
    assert renamed["kind"] == "renamed"
    assert renamed["old_path"] == "src/old_name.py"
    assert renamed["added"] == 1 and renamed["removed"] == 1

    assert facts["first"]
    assert all(place["path"] == "src/new_name.py" for place in facts["first"])
    assert all(place["first"] >= 47 for place in facts["first"])
    assert not any(
        touch["kind"] == "deleted" and touch["path"] == "src/old_name.py"
        for touch in facts["touches"]
    )
    assert not any(touch["line"] <= 3 for touch in facts["touches"])


def test_page_subdirectory_session_strips_prefix_and_drops_siblings(
    client: TestClient, tmp_path: Path
) -> None:
    repo = make_repo(tmp_path / "monorepo")
    for rel in ("apps/web/src/app.py", "apps/web/tests/test_app.py", "apps/api/tests/test_api.py"):
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("VALUE = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Monorepo")

    web_dir = repo / "apps" / "web"
    (web_dir / "src" / "app.py").write_text("VALUE = 2\n")

    sid = _create_session(client, web_dir, title="Web subproject")
    app = client.app  # type: ignore[attr-defined]
    assert client.portal is not None
    record = app.state.work.record_of(sid)
    assert record is not None

    tree = client.portal.call(_ephemeral_tree, str(web_dir))
    assert tree is not None
    record.facts = Facts(branch="main", target="main", tree=tree)
    record.guard_tree = tree
    record.guard_findings = [
        GuardFinding(id="g1", path="apps/web/tests/test_app.py", name="test_web", kind="always_true", clear=True, after_line=1),
        GuardFinding(id="g2", path="apps/api/tests/test_api.py", name="test_api", kind="always_true", clear=True, after_line=1),
    ]
    record.read_first = ReadFirst(
        tree=tree,
        places=[
            ReadPlace(path="apps/web/src/app.py", first=1, last=1, reason="Changed value", weight=15),
            ReadPlace(path="apps/api/tests/test_api.py", first=1, last=1, reason="Sibling", weight=15),
        ],
        touches=[
            ReadTouch(
                kind="auth",
                path="apps/web/src/app.py",
                line=1,
                detail="Auth config",
                callers=["apps/web/src/app.py:1", "apps/api/handler.py:9"],
            ),
            ReadTouch(kind="auth", path="apps/api/tests/test_api.py", line=1, detail="Sibling"),
        ],
    )

    resp = client.get(f"/api/sessions/{sid}/page")
    assert resp.status_code == 200
    facts = _extract_facts(resp.text)

    assert [item["path"] for item in facts["files"]] == ["src/app.py"]
    assert [item["path"] for item in facts["tests"]] == ["tests/test_app.py"]
    assert [item["path"] for item in facts["first"]] == ["src/app.py"]
    assert [item["path"] for item in facts["touches"]] == ["src/app.py"]
    assert facts["touches"][0]["callers"] == ["src/app.py:1", "apps/api/handler.py:9"]


def test_head_lines_skips_dataless_files_and_batches_off_event_loop(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    evicted = tmp_path / "cloud.py"
    evicted.write_text("# @generated\nX = 1\n")

    def fake_lstat(_: Any) -> Any:
        return SimpleNamespace(st_mode=stat.S_IFREG | 0o644, st_flags=request_page._IS_ELSEWHERE)

    def fail_open(*_: Any, **__: Any) -> Any:
        raise AssertionError("must not open dataless file")

    with monkeypatch.context() as patch:
        patch.setattr(os, "lstat", fake_lstat)
        patch.setattr(builtins, "open", fail_open)
        assert request_page._head_lines(str(tmp_path), "cloud.py") == ()

    repo = make_repo(tmp_path / "batched")
    (repo / "README.md").write_text("# Docs\n")
    (repo / "src").mkdir()
    (repo / "src" / "mod.py").write_text("X = 1\n")
    sid = _create_session(client, repo, title="Batched heads")
    assert client.portal is not None
    loop_tid = client.portal.call(threading.get_ident)

    calls: list[tuple[int, list[str]]] = []
    real_batch = request_page._read_head_lines_batch

    def spy_batch(ws: str, paths: list[str]) -> dict[str, tuple[str, ...]]:
        calls.append((threading.get_ident(), list(paths)))
        return real_batch(ws, paths)

    monkeypatch.setattr(request_page, "_read_head_lines_batch", spy_batch)
    resp = client.get(f"/api/sessions/{sid}/page")
    assert resp.status_code == 200
    assert len(calls) == 1
    worker_tid, inspected = calls[0]
    assert worker_tid != loop_tid
    assert inspected == ["src/mod.py"]
