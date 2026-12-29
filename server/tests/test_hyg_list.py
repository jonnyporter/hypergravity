"""`hyg ls`, `hyg pin`, `hyg later`, and `hyg archive` against a real helper."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_hyg import until
from test_hyg_files import Home

from hypergravity_server import words as texts
from hypergravity_server.hyg import commands as c
from hypergravity_server.hyg import words
from hypergravity_server.hyg.__main__ import HELP, read
from hypergravity_server.hyg.mac import HygProblem, Mac
from hypergravity_server.hyg.screen import Screen


@pytest.fixture
def home(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Home]:
    made = Home(tmp_path_factory.mktemp("hyg_list").resolve())
    yield made
    made.close()


def _create_session(home: Home, folder: Path, title: str) -> dict[str, Any]:
    return dict(home.api("POST", "/api/sessions", json={"workspace_path": str(folder), "title": title}))


def _raw_hyg(home: Home, folder: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "hypergravity_server.hyg", *args],
        env=home.env,
        cwd=folder,
        text=True,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=40,
        start_new_session=True,
    )


def _run_with_mock(handler: Any, argv: list[str], cwd: Path) -> tuple[int, str, str]:
    import asyncio

    _, args, action = read(argv)
    args.folder = str(cwd)
    out, err = io.StringIO(), io.StringIO()
    screen = Screen(out=out, err=err)

    async def go() -> int:
        client = httpx.AsyncClient(base_url="http://127.0.0.1", transport=httpx.MockTransport(handler))
        async with Mac("http://127.0.0.1", "tok", client=client) as mac:
            return await action(c.Desk(mac, screen, None, args))  # type: ignore[arg-type]

    code = asyncio.run(go())
    return code, out.getvalue(), err.getvalue()


def test_read_list_and_org_commands() -> None:
    assert words.HELP_LIST_EXTRA in HELP
    assert "hyg pin" in HELP and "hyg later" in HELP and "hyg archive" in HELP

    name, args, _ = read(["ls", "--project", "--search", "rate", "limits", "--json"])
    assert name == "ls"
    assert args.project is True
    assert args.search == ["rate", "limits"]
    assert args.json is True

    _, args, _ = read(["ls", "--later", "--archived", "--here", "--all"])
    assert (args.later, args.archived, args.here, args.all) == (True, True, True, True)

    with pytest.raises(HygProblem):
        read(["ls", "--search"])

    _, args, _ = read(["pin", "--off", "abcd"])
    assert (args.off, args.session) == (True, ["abcd"])

    _, args, _ = read(["later", "abcd", "--until", "2h"])
    assert (args.session, args.until, args.off) == (["abcd"], "2h", False)

    _, args, _ = read(["later", "--off", "abcd"])
    assert (args.session, args.off, args.until) == (["abcd"], True, None)

    _, args, _ = read(["archive", "--undo", "abcd"])
    assert (args.undo, args.session) == (True, ["abcd"])


def test_ls_empty_order_project_hints_and_here(home: Home) -> None:
    alpha = home.folder("alpha")
    beta = home.folder("beta")
    sub = alpha / "sub"
    sub.mkdir()

    # Empty state before any session exists.
    empty = home.hyg(alpha, "ls")
    assert empty.returncode == 0
    assert empty.stdout.strip() == 'No sessions yet. Start one with: hyg "fix the failing test"'

    # Create a failing session in alpha (needs_you with `Try again: hyg go`), a done session in alpha,
    # and a done session in beta.
    assert home.hyg(alpha, "[fail]").returncode == 1
    failing = max(home.api("GET", "/api/sessions")["sessions"], key=lambda s: s["created_at"])
    alpha_done = _create_session(home, alpha, "Alpha task")
    beta_done = _create_session(home, beta, "Beta task")

    listed = home.hyg(alpha, "ls")
    assert listed.returncode == 0
    out = listed.stdout
    assert out.startswith(texts.STATES["needs_you"])
    assert "Try again: hyg go" in out
    assert texts.STATES["done"] in out
    assert out.index(texts.STATES["needs_you"]) < out.index(texts.STATES["done"])

    # Pinning a done session moves it into Pinned above Done and shows the pinned mark.
    pinned = home.hyg(alpha, "pin", alpha_done["id"])
    assert pinned.returncode == 0
    assert "Pinned “Alpha task”." in pinned.stdout
    after_pin = home.hyg(alpha, "ls").stdout
    assert after_pin.index(texts.STATES["needs_you"]) < after_pin.index(words.PINNED) < after_pin.index(texts.STATES["done"])
    assert "Alpha task (pinned)" in after_pin

    # Pinning a needs_you session keeps it under Needs you with the pinned mark.
    assert home.hyg(alpha, "pin", failing["id"]).returncode == 0
    after_fail_pin = home.hyg(alpha, "ls").stdout
    needs_section = after_fail_pin.split(words.PINNED, 1)[0]
    assert "(pinned)" in needs_section

    # By project puts alpha (with needs_you) before beta, with counts.
    by_project = home.hyg(alpha, "ls", "--project").stdout
    assert "alpha  2" in by_project and "beta  1" in by_project
    assert by_project.index("alpha  2") < by_project.index("beta  1")

    # --project --json orders sessions by project.
    proj_json = json.loads(home.hyg(alpha, "ls", "--project", "--json").stdout)
    assert [s["project_path"] for s in proj_json] == [str(alpha), str(alpha), str(beta)]

    # --here works from a subdirectory and filters to that project.
    here_json = json.loads(home.hyg(sub, "ls", "--here", "--json").stdout)
    assert {s["id"] for s in here_json} == {failing["id"], alpha_done["id"]}
    assert beta_done["id"] not in {s["id"] for s in here_json}


def test_ls_search_includes_archived_and_respects_here_and_secrets(home: Home) -> None:
    alpha = home.folder("search-alpha")
    beta = home.folder("search-beta")
    secret = "s3cr3tListValue9"
    (alpha / ".env").write_text(f"API_SECRET={secret}\n")

    target = _create_session(home, alpha, "Archive search target")
    assert home.hyg(alpha, "go", "-s", target["id"], f"discuss quicksand42 and {secret}").returncode == 0
    _create_session(home, beta, "Unrelated beta work")

    # Archive target so normal ls hides it, while search still finds it and labels it archived.
    assert home.hyg(alpha, "archive", target["id"]).returncode == 0
    normal = home.hyg(alpha, "ls").stdout
    assert target["title"] not in normal
    assert words.archived_hint(1) in normal
    here_empty = home.hyg(alpha, "ls", "--here").stdout
    assert words.NO_ACTIVE_SESSIONS in here_empty
    assert words.archived_hint(1) in here_empty

    # Unquoted multi-word search finds archived message content.
    found = home.hyg(beta, "ls", "--search", "discuss", "quicksand42")
    assert found.returncode == 0
    assert "(archived)" in found.stdout
    assert "message:" in found.stdout and "quicksand42" in found.stdout

    # --search --json returns a list with top-level session fields and match metadata.
    hits = json.loads(home.hyg(beta, "ls", "--search", "quicksand42", "--json").stdout)
    assert len(hits) == 1
    assert hits[0]["id"] == target["id"]
    assert hits[0]["archived_at"] is not None
    assert hits[0]["match"]["in"] == "message"
    assert hits[0]["match"]["message_id"]

    # --search --here filters by folder; --search --archived matches only archived hits.
    assert home.hyg(beta, "ls", "--search", "quicksand42", "--here").stdout.strip() == words.SEARCH_NO_MATCH
    assert json.loads(home.hyg(beta, "ls", "--search", "quicksand42", "--here", "--json").stdout) == []
    assert target["id"] == json.loads(home.hyg(alpha, "ls", "--search", "quicksand42", "--here", "--json").stdout)[0]["id"]
    assert target["id"] == json.loads(home.hyg(beta, "ls", "--search", "quicksand42", "--archived", "--json").stdout)[0]["id"]

    # Secrets from .env never appear in search results.
    assert json.loads(home.hyg(alpha, "ls", "--search", secret, "--json").stdout) == []
    assert home.hyg(alpha, "ls", "--search", "nomatch999").stdout.strip() == words.SEARCH_NO_MATCH

    # A session set aside and then archived is excluded from --search --later unless --archived is also set.
    assert home.hyg(alpha, "archive", "--undo", target["id"]).returncode == 0
    assert home.hyg(alpha, "later", target["id"], "--until", "2h").returncode == 0
    assert home.hyg(alpha, "archive", target["id"]).returncode == 0
    assert home.hyg(alpha, "ls", "--search", "quicksand42", "--later").stdout.strip() == words.SEARCH_NO_MATCH
    assert json.loads(home.hyg(alpha, "ls", "--search", "quicksand42", "--later", "--json").stdout) == []
    both_hits = json.loads(home.hyg(alpha, "ls", "--search", "quicksand42", "--later", "--archived", "--json").stdout)
    assert [h["id"] for h in both_hits] == [target["id"]]


def test_ls_all_and_archived_over_50_sessions(home: Home) -> None:
    folder = home.folder("many")
    created_ids: list[str] = []
    for i in range(55):
        created_ids.append(_create_session(home, folder, f"Active item {i:02d}")["id"])

    # Normal ls caps at 15 and points to --all.
    capped = home.hyg(folder, "ls").stdout
    assert capped.count("Active item ") == 15
    assert "40 more: hyg ls --all" in capped
    here_capped = home.hyg(folder, "ls", "--here").stdout
    assert "40 more: hyg ls --here --all" in here_capped

    # --all displays all 55 active sessions.
    everything = home.hyg(folder, "ls", "--all").stdout
    for i in range(55):
        assert f"Active item {i:02d}" in everything
    assert "more: hyg ls --all" not in everything

    # --json returns all 55 active sessions.
    as_json = json.loads(home.hyg(folder, "ls", "--json").stdout)
    assert len(as_json) == 55

    # Archive 52 sessions to verify pagination beyond the helper's 50-row page limit.
    for sid in created_ids[:52]:
        home.api("PATCH", f"/api/sessions/{sid}", json={"archived": True})

    arch_capped = home.hyg(folder, "ls", "--archived").stdout
    assert arch_capped.startswith(words.ARCHIVED)
    assert arch_capped.count("Active item ") == 15
    assert "37 more: hyg ls --archived --all" in arch_capped
    arch_here_capped = home.hyg(folder, "ls", "--archived", "--here").stdout
    assert "37 more: hyg ls --archived --here --all" in arch_here_capped

    arch_all = home.hyg(folder, "ls", "--archived", "--all").stdout
    assert arch_all.count("Active item ") == 52
    assert "more: hyg ls --archived --all" not in arch_all

    arch_json = json.loads(home.hyg(folder, "ls", "--archived", "--json").stdout)
    assert len(arch_json) == 52
    assert all(row["archived_at"] is not None for row in arch_json)

    # Active list now has only 3 remaining sessions and shows Archived, 52 footer.
    active_after = home.hyg(folder, "ls").stdout
    assert active_after.count("Active item ") == 3
    assert words.archived_hint(52) in active_after


def test_pin_later_and_archive_commands_with_off_and_undo(home: Home) -> None:
    folder = home.folder("org")
    session = _create_session(home, folder, "Rate limits")
    sid = session["id"]

    # Pin and unpin.
    pin_on = home.hyg(folder, "pin", sid)
    assert pin_on.returncode == 0 and pin_on.stdout.strip() == "Pinned “Rate limits”."
    assert home.api("GET", f"/api/sessions/{sid}")["session"]["pinned"] is True

    pin_off = home.hyg(folder, "pin", "--off", sid)
    assert pin_off.returncode == 0 and pin_off.stdout.strip() == "Unpinned “Rate limits”."
    assert home.api("GET", f"/api/sessions/{sid}")["session"]["pinned"] is False

    # Later default ("needs_you"), then --off.
    snooze = home.hyg(folder, "later", sid)
    assert snooze.returncode == 0 and "until it needs you." in snooze.stdout
    assert home.api("GET", f"/api/sessions/{sid}")["session"]["later_until"] == "needs_you"
    assert "Rate limits" not in home.hyg(folder, "ls").stdout
    assert words.later_hint(1) in home.hyg(folder, "ls").stdout
    later_out = home.hyg(folder, "ls", "--later").stdout
    assert later_out.startswith(words.LATER)
    assert "Rate limits" in later_out and words.UNTIL_NEEDS_YOU in later_out

    bring_back = home.hyg(folder, "later", "--off", sid)
    assert bring_back.returncode == 0 and bring_back.stdout.strip() == "Brought back “Rate limits”."
    assert home.api("GET", f"/api/sessions/{sid}")["session"]["later_until"] is None

    # Later with explicit future ISO-8601 UTC timestamp and relative duration.
    future = (datetime.now(UTC) + timedelta(hours=3)).replace(microsecond=0)
    stamp = future.strftime("%Y-%m-%dT%H:%M:%SZ")
    timed = home.hyg(folder, "later", sid, "--until", stamp)
    assert timed.returncode == 0 and "Set aside “Rate limits” until " in timed.stdout
    assert home.api("GET", f"/api/sessions/{sid}")["session"]["later_until"] == stamp
    assert json.loads(home.hyg(folder, "ls", "--later", "--json").stdout)[0]["id"] == sid

    rel = home.hyg(folder, "later", sid, "--until", "2h")
    assert rel.returncode == 0
    rel_until = home.api("GET", f"/api/sessions/{sid}")["session"]["later_until"]
    parsed_rel = datetime.fromisoformat(rel_until.replace("Z", "+00:00"))
    delta = (parsed_rel - datetime.now(UTC)).total_seconds()
    assert 7000 <= delta <= 7300

    # Invalid past timestamp and conflicting flags exit 1.
    bad_time = home.hyg(folder, "later", sid, "--until", "2020-01-01T00:00:00Z")
    assert bad_time.returncode == 1 and texts.BAD_LATER_TIME in bad_time.stderr
    conflict = home.hyg(folder, "later", sid, "--until", "2h", "--off")
    assert conflict.returncode == 1 and words.LATER_FLAG_CONFLICT in conflict.stderr
    assert home.hyg(folder, "later", "--off", sid).returncode == 0

    # Archive and undo with full UUID and short prefix.
    arch = home.hyg(folder, "archive", sid)
    assert arch.returncode == 0 and arch.stdout.strip() == "Archived “Rate limits”."
    assert home.api("GET", f"/api/sessions/{sid}")["session"]["archived_at"] is not None
    assert "Rate limits" not in home.hyg(folder, "ls").stdout
    assert "Rate limits" in home.hyg(folder, "ls", "--archived").stdout

    # Pin --off and later --off also resolve archived targets.
    assert home.hyg(folder, "pin", "--off", sid).returncode == 0
    assert home.hyg(folder, "later", "--off", sid).returncode == 0

    undo_full = home.hyg(folder, "archive", "--undo", sid)
    assert undo_full.returncode == 0 and undo_full.stdout.strip() == "Restored “Rate limits”."
    assert home.api("GET", f"/api/sessions/{sid}")["session"]["archived_at"] is None
    assert "Rate limits" in home.hyg(folder, "ls").stdout

    not_archived = home.hyg(folder, "archive", "--undo", sid)
    assert not_archived.returncode == 1 and "“Rate limits” isn’t archived." in not_archived.stderr

    assert home.hyg(folder, "archive", sid).returncode == 0
    undo_short = home.hyg(folder, "archive", "--undo", sid[:4])
    assert undo_short.returncode == 0 and undo_short.stdout.strip() == "Restored “Rate limits”."
    assert home.api("GET", f"/api/sessions/{sid}")["session"]["archived_at"] is None

    # Running session cannot be archived until stopped. Use a scripted model wait so the test
    # stays active without relying on nested shell sandboxing.
    state = json.loads(home.state.read_text())
    state["scripts"] = {"hold-open": [{"wait": 60, "content": "Done."}]}
    home.state.write_text(json.dumps(state))
    started = _raw_hyg(home, folder, "-d", "--mode", "auto", "hold-open")
    assert started.returncode == 0, started.stderr
    running_id = started.stdout.strip()
    until(lambda: any(s["id"].startswith(running_id) and s["is_active"] for s in home.api("GET", "/api/sessions")["sessions"]))
    refused = home.hyg(folder, "archive", running_id)
    assert refused.returncode == 1 and texts.STOP_BEFORE_ARCHIVE in refused.stderr
    running_full = next(s for s in home.api("GET", "/api/sessions")["sessions"] if s["id"].startswith(running_id))
    assert running_full["archived_at"] is None
    assert home.hyg(folder, "stop", running_id).returncode == 0


def test_ready_hint_and_older_helper_without_org_fields(tmp_path: Path) -> None:
    # A ready row with a next step prints its command hint; working and done rows do not.
    sessions = [
        {
            "id": "aaaa1111",
            "title": "Billing API",
            "workspace_path": str(tmp_path / "harbor-api"),
            "updated_at": "2026-12-26T10:00:00Z",
            "work": {
                "state": "ready",
                "why": "checked",
                "line": "34 checks passed, no clash",
                "order": 100,
                "next": {"do": "land", "title": "Merge into main", "agent": None},
            },
        },
        {
            "id": "bbbb2222",
            "title": "Export CSV",
            "workspace_path": str(tmp_path / "harbor-api"),
            "updated_at": "2026-12-26T09:50:00Z",
            "work": {
                "state": "working",
                "why": "writing",
                "line": "Writing importer.py",
                "order": 200,
                "next": {"do": "stop", "title": "Stop", "agent": None},
            },
        },
    ]

    def old_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/api/sessions":
            return httpx.Response(200, json={"sessions": sessions})
        if request.method == "PATCH" and request.url.path.startswith("/api/sessions/"):
            return httpx.Response(200, json=sessions[0])
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    code, out, _ = _run_with_mock(old_handler, ["ls"], tmp_path)
    assert code == 0
    assert "Merge into main: hyg land" in out
    assert "Stop: hyg stop" not in out

    for argv in (
        ["pin", "aaaa"],
        ["later", "aaaa"],
        ["archive", "aaaa"],
        ["archive", "--undo", "aaaa"],
        ["ls", "--archived"],
        ["ls", "--archived", "--json"],
        ["ls", "--later"],
        ["ls", "--later", "--json"],
    ):
        with pytest.raises(HygProblem, match="Update Hypergravity on your computer to use this command"):
            _run_with_mock(old_handler, argv, tmp_path)


def test_resolve_prefers_exact_archived_over_active_substring(tmp_path: Path) -> None:
    sessions = [
        {
            "id": "1111aaaa-0000-0000-0000-000000000000",
            "title": "Investigate abcd1234",
            "workspace_path": str(tmp_path / "repo"),
            "updated_at": "2026-12-26T10:00:00Z",
            "pinned": False,
            "later_until": None,
            "archived_at": None,
        },
        {
            "id": "2222bbbb-0000-0000-0000-000000000000",
            "title": "Fix login tests",
            "workspace_path": str(tmp_path / "repo"),
            "updated_at": "2026-12-26T09:50:00Z",
            "pinned": False,
            "later_until": None,
            "archived_at": None,
        },
        {
            "id": "3333cccc-0000-0000-0000-000000000000",
            "title": "Shared",
            "workspace_path": str(tmp_path / "repo"),
            "updated_at": "2026-12-26T09:40:00Z",
            "pinned": False,
            "later_until": None,
            "archived_at": None,
        },
        {
            "id": "abcd1234-0000-0000-0000-000000000000",
            "title": "Fix login",
            "workspace_path": str(tmp_path / "repo"),
            "updated_at": "2026-12-26T09:30:00Z",
            "pinned": True,
            "later_until": "needs_you",
            "archived_at": "2026-12-26T09:35:00Z",
        },
        {
            "id": "4444dddd-0000-0000-0000-000000000000",
            "title": "Shared",
            "workspace_path": str(tmp_path / "repo"),
            "updated_at": "2026-12-26T09:20:00Z",
            "pinned": False,
            "later_until": None,
            "archived_at": "2026-12-26T09:25:00Z",
        },
    ]
    by_id = {s["id"]: s for s in sessions}
    patched: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/api/sessions":
            assert request.url.params["include_archived"] == "true"
            return httpx.Response(200, json={"sessions": sessions, "archived_count": 2})
        if request.method == "PATCH" and request.url.path.startswith("/api/sessions/"):
            sid = request.url.path.rsplit("/", 1)[-1]
            patched.append(sid)
            return httpx.Response(200, json=by_id[sid])
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    archived_id = "abcd1234-0000-0000-0000-000000000000"
    for argv in (
        ["pin", "abcd1234"],
        ["pin", "--off", "abcd1234"],
        ["later", "--off", "abcd1234"],
        ["archive", "abcd1234"],
        ["pin", "Fix login"],
    ):
        patched.clear()
        code, _, _ = _run_with_mock(handler, argv, tmp_path)
        assert code == 0
        assert patched == [archived_id], argv

    # Active still wins within the same match rank.
    patched.clear()
    code, _, _ = _run_with_mock(handler, ["pin", "Shared"], tmp_path)
    assert code == 0
    assert patched == ["3333cccc-0000-0000-0000-000000000000"]


def test_ls_search_has_more_and_filtered_cap_warnings(tmp_path: Path) -> None:
    here = (tmp_path / "here").resolve()
    other = (tmp_path / "other").resolve()
    here.mkdir()
    other.mkdir()

    def make_hit(i: int, folder: Path, *, archived_at: str | None = None) -> dict[str, Any]:
        return {
            "session": {
                "id": f"hit-{i:03d}",
                "title": f"Hit {i:03d}",
                "workspace_path": str(folder),
                "updated_at": "2026-12-26T10:00:00Z",
                "archived_at": archived_at,
                "later_until": None,
            },
            "match": {"in": "title", "text": f"Hit {i:03d}", "at": [0, 3], "message_id": None},
        }

    seen_params: list[dict[str, str]] = []
    current_hits: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET" and request.url.path == "/api/sessions/search"
        params = dict(request.url.params)
        seen_params.append(params)
        limit = int(params["limit"])
        return httpx.Response(
            200,
            json={"results": current_hits[:limit], "has_more": True, "is_indexing": False},
        )

    # Filtered search hitting the 100-row cap with zero kept hits warns on stderr instead of claiming no matches.
    current_hits = [make_hit(i, other) for i in range(100)]
    code, out, err = _run_with_mock(handler, ["ls", "--search", "retry", "--archived"], here)
    assert code == 0 and out == "" and words.search_filtered_capped(100) in err
    assert seen_params[-1]["limit"] == "100" and seen_params[-1]["include_archived"] == "true"

    code, out, err = _run_with_mock(handler, ["ls", "--search", "retry", "--archived", "--json"], here)
    assert code == 0 and json.loads(out) == [] and words.search_filtered_capped(100) in err

    code, out, err = _run_with_mock(handler, ["ls", "--search", "retry", "--here"], here)
    assert code == 0 and out == "" and words.search_filtered_capped(100) in err

    # --later without --archived requests include_archived=false.
    _run_with_mock(handler, ["ls", "--search", "foo", "--later"], here)
    assert seen_params[-1]["include_archived"] == "false"
    _run_with_mock(handler, ["ls", "--search", "foo", "--later", "--archived"], here)
    assert seen_params[-1]["include_archived"] == "true"

    # Unfiltered capped footer marks the count incomplete, and --all / --json warn on stderr at 100.
    code, out, err = _run_with_mock(handler, ["ls", "--search", "api"], here)
    assert code == 0 and err == ""
    assert seen_params[-1]["limit"] == "40"
    assert "25+ more: hyg ls --search api --all" in out

    code, out, err = _run_with_mock(handler, ["ls", "--search", "api", "--all"], here)
    assert code == 0 and words.search_capped(100) in err and "more:" not in out
    assert seen_params[-1]["limit"] == "100"

    code, out, err = _run_with_mock(handler, ["ls", "--search", "api", "--json"], here)
    assert code == 0 and len(json.loads(out)) == 100 and words.search_capped(100) in err

    # Filtered search with > 15 kept hits marks the footer incomplete and keeps --here.
    current_hits = [make_hit(i, here if i < 20 else other) for i in range(100)]
    code, out, err = _run_with_mock(handler, ["ls", "--search", "api", "--here"], here)
    assert code == 0 and words.search_filtered_capped(100) in err
    assert "5+ more: hyg ls --search api --here --all" in out


def test_archived_pagination_deduplicates_concurrent_shift(tmp_path: Path) -> None:
    def make_arch(i: int) -> dict[str, Any]:
        return {
            "id": f"arch-{i:02d}",
            "title": f"Arch {i:02d}",
            "workspace_path": str(tmp_path / "repo"),
            "updated_at": f"2026-12-01T00:00:{i % 60:02d}Z",
            "archived_at": f"2026-12-02T00:00:{i % 60:02d}Z",
        }

    all_rows = [make_arch(i) for i in range(60)]

    def shift_handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET" and request.url.path == "/api/sessions"
        offset = int(request.url.params["offset"])
        if offset == 0:
            return httpx.Response(200, json={"sessions": all_rows[:50], "archived_count": 60, "has_more": True})
        return httpx.Response(200, json={"sessions": all_rows[49:], "archived_count": 61, "has_more": False})

    code, out, _ = _run_with_mock(shift_handler, ["ls", "--archived", "--json"], tmp_path)
    assert code == 0
    rows = json.loads(out)
    assert len(rows) == 60
    assert len({r["id"] for r in rows}) == 60

    code, out, _ = _run_with_mock(shift_handler, ["ls", "--archived", "--all"], tmp_path)
    assert code == 0
    assert out.count("Arch 49") == 1
    assert "more:" not in out


def test_ls_here_empty_when_only_other_project_is_archived(tmp_path: Path) -> None:
    here = (tmp_path / "here").resolve()
    other = (tmp_path / "other").resolve()
    here.mkdir()
    other.mkdir()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("archived_only") == "true":
            return httpx.Response(
                200,
                json={
                    "sessions": [
                        {
                            "id": "arch-other",
                            "title": "Other archived",
                            "workspace_path": str(other),
                            "updated_at": "2026-12-26T10:00:00Z",
                            "archived_at": "2026-12-26T10:05:00Z",
                        }
                    ],
                    "archived_count": 1,
                    "has_more": False,
                },
            )
        return httpx.Response(200, json={"sessions": [], "archived_count": 1})

    code, out, _ = _run_with_mock(handler, ["ls", "--here"], here)
    assert code == 0
    assert out.strip() == 'No sessions yet. Start one with: hyg "fix the failing test"'


def test_talk_archive_undo_does_not_inject_active_session(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import asyncio

    from hypergravity_server.hyg import __main__ as hyg_main

    inputs = iter(["hello", "/archive", "/archive --undo"])

    def fake_one_message() -> str:
        try:
            return next(inputs)
        except StopIteration as exc:
            raise EOFError from exc

    recorded: list[tuple[Any, list[str], bool]] = []

    async def fake_begin(desk: Any) -> dict[str, str]:
        return {"id": "active-1"}

    async def fake_follow(
        desk: Any, session: dict[str, Any], text: str | None, *, stops: bool = True,
        worker: dict[str, str] | None = None,
    ) -> int:
        assert worker is None
        return 0

    def fake_start(args: Any, command: Any, screen: Screen) -> int:
        if command is c.archive:
            recorded.append((command, list(args.session), bool(args.undo)))
            return 0
        return asyncio.run(command(c.Desk(None, screen, None, args)))  # type: ignore[arg-type]

    monkeypatch.setattr(hyg_main, "_one_message", fake_one_message)
    monkeypatch.setattr(hyg_main, "_start", fake_start)
    monkeypatch.setattr(c, "begin", fake_begin)
    monkeypatch.setattr(c, "follow", fake_follow)

    _, args, _ = read(["-C", str(tmp_path)])
    screen = Screen(out=io.StringIO(), err=io.StringIO())
    assert hyg_main.talk(args, screen) == 0
    assert recorded == [
        (c.archive, ["active-1"], False),
        (c.archive, [], True),
    ]


def test_project_moves(home: Home) -> None:
    folder = home.folder("group")
    session = home.api("POST", "/api/sessions", json={"workspace_path": str(folder)})
    for flag, pinned, archived in (
        ("pin", True, False), ("archive", True, True), ("unarchive", True, False), ("unpin", False, False),
    ):
        result = home.hyg(folder, "project", "--" + flag, "--json")
        assert result.returncode == 0, result.stderr
        picture = json.loads(result.stdout)
        projects = home.api("GET", "/api/projects")["projects"]
        listed = next(row for row in projects if row["path"] == str(folder))
        for row in (picture, listed):
            assert row["pinned"] is pinned and row["archived"] is archived
        current = home.api("GET", f"/api/sessions/{session['id']}")["session"]
        assert not current.get("archived_at") and not current.get("pinned")
