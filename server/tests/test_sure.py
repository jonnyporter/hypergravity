"""A decision is good for exactly what the person saw, just once."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from office import client, git, make_repo, own_surroundings
from test_routes import _ROUTES

from hypergravity_server import glance, words
from hypergravity_server.computer import words as computer_words
from hypergravity_server.models import ApprovalRequest
from hypergravity_server.sure.actions import CONDITIONAL, ROUTES, action

CURRENT = {"X-Hypergravity-Sure": "1"}


def session(client: TestClient, folder: Path) -> str:
    result = client.post("/api/sessions", json={"workspace_path": str(folder)})
    assert result.is_success, result.text
    return "/api/sessions/" + result.json()["id"]


def see(client: TestClient, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    reply = client.post("/api/sure", json={"method": method, "path": path, "body": body}, headers=CURRENT)
    assert reply.status_code == 200, reply.text
    assert reply.headers["Cache-Control"] == "no-store"
    return reply.json()


def yes(view: dict[str, Any]) -> dict[str, str]:
    return {**CURRENT, "X-Hypergravity-Code": view["code"]}


def test_names_match_registered_routes() -> None:
    assert not (ROUTES.keys() | CONDITIONAL) - _ROUTES.keys()
    assert not set(ROUTES.values()) - words.SURE_ACTIONS.keys()


def test_revoke_one_app_permission_shows_which_one(client: TestClient, tmp_path: Path) -> None:
    owner = session(client, tmp_path).split("/")[-1]
    allowed = client.app.state.computer.allowed
    what = "com.example.mail"
    allowed.allow(owner, "", what, "Mail", "run")
    allowed.allow(owner, "", what, "Mail", "session")
    path = "/api/computer/revoke"
    body = {"owner": owner, "what": what, "until": "session"}
    result = client.post(path, json=body, headers=CURRENT)
    assert result.status_code == 409
    view = result.json()["sure"]
    assert "Mail" in view["title"] and computer_words.FOR_THE_TASK in view["facts"]
    assert len(allowed.grants()) == 2
    allowed.allow(owner, "", what, "New Mail", "session")
    stale = client.post(path, json=body, headers=yes(view))
    assert stale.status_code == 409 and len(allowed.grants()) == 2
    fresh = see(client, "POST", path, body)
    assert "New Mail" in fresh["title"]
    done = client.post(path, json=body, headers=yes(fresh))
    assert [g["allowed"]["until"] for g in done.json()["grants"]] == ["run"]
    assert client.post("/api/computer/stop", headers=CURRENT).status_code == 200


def test_a_permission_for_work_without_a_project_can_be_taken_back(client: TestClient) -> None:
    allowed = client.app.state.computer.allowed
    allowed.allow("a", "", "com.example.mail", "Mail", "project")
    row = client.get("/api/computer/grants", headers=CURRENT).json()["grants"][0]
    assert (row["owner"], row["title"]) == ("", computer_words.WITHOUT_PROJECT)
    path, body = "/api/computer/revoke", {"owner": "", "what": "com.example.mail", "until": "project"}
    view = see(client, "POST", path, body)
    assert "Mail" in view["title"] and computer_words.WITHOUT_PROJECT in view["facts"]
    assert client.post(path, json=body, headers=yes(view)).json() == {"grants": []}


def test_new_outside_text_retires_the_permission_to_restore_mode(client: TestClient, tmp_path: Path) -> None:
    assert client.portal
    path = session(client, tmp_path)
    sid = path.rsplit("/", 1)[-1]
    keeper = client.app.state.work
    assert client.portal.call(keeper.taint, sid, "first.example")
    target = path + "/reset-care"
    first = see(client, "POST", target)
    assert "first.example" in first["facts"]
    assert client.portal.call(keeper.taint, sid, "second.example")
    stopped = client.post(target, headers=yes(first))
    assert stopped.status_code == 409
    fresh = stopped.json()["sure"]
    assert "second.example" in fresh["facts"]
    assert keeper.is_tainted(sid)
    assert client.post(target, headers=yes(fresh)).is_success
    assert not keeper.is_tainted(sid)


def test_endpoint_review_hides_keys_and_notices_a_changed_endpoint(client: TestClient) -> None:
    assert client.portal
    db = client.app.state.db
    client.portal.call(db.create_agent_endpoint, "api:fruit", "Fruit", "openai", "https://example.test",
                       "test", [], "private-reference")
    target = "/api/agents/endpoints/api:fruit"
    assert not see(client, "PATCH", target, {"name": "Updated"})["required"]
    replace = see(client, "PATCH", target, {"api_key": "private-value"})
    assert "Fruit" in replace["title"] and "private-" not in str(replace)
    first = see(client, "PATCH", target, {"clear_key": True})
    assert "private-" not in str(first)

    async def renamed() -> None:
        await db.update_agent_endpoint("api:fruit", name="Changed")

    client.portal.call(renamed)
    stopped = client.patch(target, json={"clear_key": True}, headers=yes(first))
    assert stopped.status_code == 409
    assert "Changed" in stopped.json()["sure"]["title"]


def test_a_new_widget_in_the_same_slot_is_not_deleted(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    now = 1_800_000_000
    monkeypatch.setattr(glance, "time", SimpleNamespace(time=lambda: now))
    path = "/api/widgets/queue"
    saved = {"form": "metric", "title": "Drafts", "value": "3"}
    assert client.put(path, json=saved).is_success
    first = see(client, "DELETE", path)
    assert "Drafts" in first["facts"]
    now += 20
    assert client.put(path, json=saved | {"title": "Outbox"}).is_success
    reply = client.delete(path, headers=yes(first))
    assert reply.status_code == 409
    second = reply.json()["sure"]
    assert "Outbox" in second["facts"]
    assert client.delete(path, headers=yes(second)).json()["deleted"]


def test_only_the_second_trash_call_can_move_a_model(client: TestClient) -> None:
    path = "/api/models/trash"
    body = {"model_id": "sample"}
    assert see(client, "POST", path, body) == {"required": False}
    body["confirmed"] = True
    reply = client.post(path, headers=CURRENT, json=body)
    assert reply.status_code == 409
    assert reply.json()["sure"]["action"] == words.SURE_ACTIONS["model"]
    assert action("POST /api/hosts/{kind}/token", {}, {"clear": True}) == "keys"
    assert action("POST /api/hosts/{kind}/token", {}, {"account": "name"}) is None


def test_session_change_code_replay_and_old_client(client: TestClient, tmp_path: Path) -> None:
    path = session(client, tmp_path)
    refused = client.delete(path, headers=CURRENT)
    assert refused.status_code == 409
    first = refused.json()["sure"]
    assert first["destructive"] and not first["reversible"]
    assert client.patch(path, json={"title": "Now edited"}).is_success
    changed = client.delete(path, headers=yes(first))
    assert changed.status_code == 409
    fresh = changed.json()["sure"]
    assert fresh["warning"] and "Now edited" in fresh["title"]
    assert fresh["warning_code"] == "changed"
    assert client.delete(path, headers=yes(first)).status_code == 409
    assert client.delete(path + "?undo=true", headers=yes(fresh)).status_code == 409
    assert client.get(path).is_success
    undoable = see(client, "DELETE", path + "?undo=true")
    assert undoable["reversible"] and not undoable["destructive"]
    assert client.delete(path + "?undo=true", headers=yes(undoable)).is_success
    restored = client.post(path + "/undo-delete").json()
    assert restored["title"] == "Now edited"
    assert client.delete(path, headers=yes(see(client, "DELETE", path))).is_success
    assert client.delete(session(client, tmp_path)).is_success


def test_apps_for_the_whole_mac_ask_once(client: TestClient, tmp_path: Path) -> None:
    here, on, off = session(client, tmp_path) + "/computer", {"is_on": True}, {"is_on": False}
    # It is on, so one session only goes back to what holds for all.
    assert client.patch(here, json=off, headers=CURRENT).is_success
    assert see(client, "PATCH", here, on) == {"required": False}
    assert client.patch(here, json=on, headers=CURRENT).json()["is_on"] is True
    assert see(client, "PATCH", "/api/computer", off) == {"required": False}
    assert client.patch("/api/computer", json=off, headers=CURRENT).is_success
    assert client.get(here).json()["is_on"] is False
    assert client.patch("/api/computer", json=on, headers=CURRENT).status_code == 409
    shown = see(client, "PATCH", "/api/computer", on)
    assert shown["reversible"] and client.patch("/api/computer", json=on, headers=yes(shown)).is_success
    assert client.get(here).json()["is_on"] is True


def test_asking_less_in_apps_is_confirmed_once(client: TestClient) -> None:
    here = "/api/computer"
    for asks in ("serious", "never"):
        want = {"asks": asks}
        assert client.patch(here, json=want, headers=CURRENT).status_code == 409
        assert client.get(here).json()["asks"] != asks
        shown = see(client, "PATCH", here, want)
        assert shown["reversible"] and shown["warning"] and shown["undo"]
        # A yes to one of them is none to the other.
        other = {"asks": "never" if asks == "serious" else "serious"}
        assert client.patch(here, json=other, headers=yes(shown)).status_code == 409
        assert client.patch(here, json=want, headers=yes(see(client, "PATCH", here, want))).json()["asks"] == asks
        assert see(client, "PATCH", here, want) == {"required": False}
    # Asking more often gives nobody anything.
    for asks in ("serious", "each"):
        assert client.patch(here, json={"asks": asks}, headers=CURRENT).json()["asks"] == asks
    assert client.patch(here, json={"asks": "sometimes"}, headers=CURRENT).status_code == 422
    assert client.patch(here, json={"is_on": False}, headers=CURRENT).is_success
    # The switch beside it is not turned on along the way.
    assert client.patch(here, json={"asks": "each", "is_on": True}, headers=CURRENT).status_code == 409


def test_switch_target_and_body_are_bound(client: TestClient, tmp_path: Path) -> None:
    here, there = (session(client, tmp_path) + "/computer" for _ in range(2))
    assert client.patch("/api/computer", json={"is_on": False}, headers=CURRENT).is_success
    on = {"is_on": True}
    assert see(client, "PATCH", here, {"is_on": False}) == {"required": False}
    assert client.patch(there, json=on, headers=yes(see(client, "PATCH", here, on))).status_code == 409
    assert client.patch(here, json=on, headers=CURRENT).status_code == 409
    assert client.get(here).json()["is_on"] is False
    approve = yes(see(client, "PATCH", here, on))
    assert client.patch(here, json=on, headers=approve).is_success
    assert client.get(here).json()["is_on"] is True
    assert client.patch(here, json=on, headers=approve).status_code == 409
    assert client.patch(here, json={"is_on": False}, headers=CURRENT).is_success
    assert client.get(here).json()["is_on"] is False


def test_edits_to_file_or_folder_call_for_another_look(client: TestClient, tmp_path: Path) -> None:
    project = tmp_path / "work"
    project.mkdir()
    path = "/api/files/delete?session=" + session(client, project).split("/")[-1]
    folder = project / "notes"
    folder.mkdir()
    key = folder / ".env"
    key.write_text("PASSWORD=test-key-never-shown")
    body = {"path": "notes"}
    first = see(client, "POST", path, body)
    assert "test-key-never-shown" not in str(first)
    key.write_text("PASSWORD=changed")
    assert client.post(path, json=body, headers=yes(first)).status_code == 409
    assert key.exists()
    fresh = see(client, "POST", path, body)
    assert fresh["reversible"]
    deleted = client.post(path, json=body, headers=yes(fresh)).json()
    assert not folder.exists()
    assert client.post(path.replace("/delete?", "/undo?"), json={"undo": deleted["undo"]}, headers=CURRENT).is_success
    assert key.read_text() == "PASSWORD=changed"


def test_branch_and_uncommitted_edits_are_checked(client: TestClient, tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "project")
    path = session(client, repo)
    first = see(client, "POST", path + "/land", {"message": "Initial"})
    assert "main" in first["title"] and first["checks"]
    assert first["warning"] and first["warning"] != first["checks"]["text"]
    assert not first["reversible"] and first["undo"] == words.SURE_REVERT
    assert first["afterwards"] == words.SURE_ON_MAC
    assert first["tasks"][0]["project"] == "project"
    git(repo, "commit", "--allow-empty", "-qm", "Move main")
    changed = client.post(path + "/land", json={"message": "Initial"}, headers=yes(first))
    assert changed.status_code == 409
    assert changed.json()["sure"]["warning"] == words.SURE_MOVED
    (repo / "a.txt").write_text("one")
    push = see(client, "POST", path + "/git/push")
    (repo / "a.txt").write_text("two")
    changed = client.post(path + "/git/push", headers=yes(push))
    assert changed.status_code == 409 and changed.json()["sure"]["warning"]
    assert git(repo, "log", "-1", "--format=%s") == "Move main"


@pytest.mark.parametrize(("route", "body", "expected"), [
    ("POST /api/sessions/{session_id}/do", {"do": "land"}, "merge"),
    ("POST /api/sessions/{session_id}/do", {"do": "allow"}, None),
    ("POST /api/approvals/{approval_id}", {"decision": "approve_always"}, "always"),
    ("POST /api/approvals/{approval_id}", {"decision": "approve_session"}, "all_edits"),
    ("POST /api/approvals/{approval_id}", {"decision": "approve"}, None),
    ("POST /api/sessions/{session_id}/git/commit", {"push": "yes"}, "commit_push"),
    ("POST /api/sessions/{session_id}/git/commit", {"push": False}, None),
    ("POST /api/rules", {"enabled": True}, "enable"),
    ("POST /api/pairing", {}, "pair"),
    ("POST /api/pairing", {"rights": "look"}, None),
])
def test_only_lasting_grants_and_serious_steps(route: str, body: dict[str, Any], expected: str | None) -> None:
    assert action(route, {}, body) == expected


def test_one_yes_is_enough_for_an_app(client: TestClient, tmp_path: Path) -> None:
    sid = session(client, tmp_path).rsplit("/", 1)[1]
    needed = {}
    for tool in ["app_look", "write_file"]:
        asked = ApprovalRequest(id=f"ask_{tool}", session_id=sid, tool_call_id=tool, tool_name=tool, summary="Use Notes?", arguments_json="{}", created_at="2026-12-27T00:00:00Z")
        client.portal.call(client.app.state.db.create_approval, asked)
        for decision in ["approve_session", "approve_always"]:
            proposed = {"method": "POST", "path": f"/api/approvals/{asked.id}", "body": {"decision": decision}}
            needed[tool, decision] = client.post("/api/sure", json=proposed, headers=CURRENT).json()["required"]
    assert needed == {
        ("app_look", "approve_session"): False, ("app_look", "approve_always"): True,
        ("write_file", "approve_session"): True, ("write_file", "approve_always"): True,
    }
    # The answer goes through without a code, as the apps send it after they have heard that none is needed.
    said = client.post("/api/approvals/ask_app_look", json={"decision": "approve_session"}, headers=CURRENT)
    assert "sure" not in said.json()
    said = client.post("/api/approvals/ask_write_file", json={"decision": "approve_session"}, headers=CURRENT)
    assert said.status_code == 409 and "sure" in said.json()


def test_push_follows_the_approved_branch_to_one_destination(client: TestClient, tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "project")
    target = tmp_path / "destination"
    git(repo, "init", "--bare", str(target))
    git(repo, "remote", "add", "origin", str(target))
    path = session(client, repo) + "/git/push"
    preview = see(client, "POST", path)
    assert str(target) in preview["facts"]
    result = client.post(path, headers=yes(preview))
    assert result.status_code == 200, result.text
    assert git(target, "rev-parse", "refs/heads/main") == git(repo, "rev-parse", "HEAD")


def test_approving_a_different_action_does_nothing(client: TestClient, tmp_path: Path) -> None:
    path = session(client, tmp_path)
    title = client.get(path).json()["session"]["title"]
    approved = yes(see(client, "DELETE", path))
    assert client.patch(path, json={"title": "Unseen"}, headers=approved).status_code == 409
    assert client.get(path).json()["session"]["title"] == title
    assert client.delete(path, headers=approved).status_code == 409


def test_pull_preview_names_the_proposed_title_and_hides_secrets(client: TestClient, tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "plums")
    git(repo, "switch", "-c", "fruit")
    path = session(client, repo) + "/git/pull-request"
    title = "Pick the plums"
    view = see(client, "POST", path, {"title": title, "body": "Only for the request"})
    assert title in view["facts"] and "fruit" in view["facts"]
    assert "Only for the request" not in str(view)
    secret = "a-local-value-for-this-test"
    (repo / ".env").write_text(f"APP_PASSWORD={secret}")
    view = see(client, "POST", path, {"title": "Pick " + secret})
    assert secret not in str(view)


def test_push_and_request_show_only_selected_repositories(client: TestClient, tmp_path: Path) -> None:
    root = tmp_path / "fruit"
    choices = []
    for name in ["plums", "apples", "pears"]:
        repo = make_repo(root / name)
        remote = str(tmp_path / (name + "-store"))
        git(repo, "clone", "--bare", ".", remote)
        git(repo, "remote", "add", "origin", remote)
        choices.append({"rel_path": name, "target": "main"})
    project = client.patch("/api/project", params={"path": str(root)}, json={"repos": choices})
    ids = {r["rel_path"]: r["id"] for r in project.json()["repos"]}
    path = session(client, root)
    repos = [{"repo_id": ids[name], "expected_tip": git(root / name, "rev-parse", "HEAD")}
             for name in ["apples", "pears"]]
    push = see(client, "POST", path + "/push-all", {"repos": repos})
    assert "plums" not in str(push["facts"])
    assert set(push["afterwards"].split(", ")) == {str(tmp_path / (n + "-store")) for n in ["apples", "pears"]}
    items = [{**repos[0], "title": "Harvest apples"}]
    pull = see(client, "POST", path + "/pull-requests", {"items": items})
    assert "Harvest apples" in str(pull["facts"]) and pull["afterwards"] == str(tmp_path / "apples-store")
    assert "pears" not in str(pull["facts"]) and "plums" not in str(pull["facts"])


def test_merge_names_changed_tests_and_remembers_only_those_seen(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from test_tests_guard_loop import _facts, _finding
    from hypergravity_server.work import WorkRecord

    repo = make_repo(tmp_path / "project")
    path = session(client, repo)
    sid = path.split("/")[-1]
    keeper = client.app.state.work
    record = WorkRecord(
        folder=str(repo), touched=["test_gate.py"], facts=_facts(), guard_tree="tree-1",
        guard_findings=[_finding(False, id=str(i), before=f"old{i}", after=f"new{i}") for i in range(5)],
    )
    keeper._records[sid] = record

    async def stable(*args: Any, **kwargs: Any) -> Any:
        return record.facts

    monkeypatch.setattr(keeper, "look", stable)
    for end in ("/land", "/request/merge", "/request/squash", "/git/pull-request", "/git/bring-back"):
        first = see(client, "POST", path + end)
        assert first["changed_tests"] and first["warning"].startswith(str(words.TEST_CHANGED))
        assert "- old0\n+ new0" in first["warning"] and "new1" not in first["warning"]
        assert "old3" not in first["warning"] and words.more_tests(4) in first["warning"]
        rich = client.post("/api/sure", json={"method": "POST", "path": path + end},
                           headers={**CURRENT, "X-Hypergravity-Test-Diff": "1"}).json()
        assert rich["warning"].splitlines()[0] == words.TEST_CHANGED
        assert "old0" not in rich["warning"]
        assert [(f["before"], f["after"]) for f in rich["comparison"]] == [
            (f"old{i}", f"new{i}") for i in range(5)
        ]
        assert not first["checks"] or first["checks"]["state"] != "passed"
    ids = first["tasks"][0]["tests"]
    assert client.post(path + "/seen", json={"tests": ids}).is_success
    assert record.seen_tests == ids
    record.guard_findings[0].id = "other"
    record.seen_tests = []
    assert client.post(path + "/seen", json={"tests": ids}).is_success
    assert not record.seen_tests
    stale = client.post(path + "/git/bring-back", headers=yes(first))
    assert stale.status_code == 409 and stale.json()["sure"]["changed_tests"]


def test_test_notice_inventory() -> None:
    import ast
    from collections import Counter
    from hypergravity_server.sure.actions import STEPS, REQUESTS
    from hypergravity_server.sure.look import TEST_ACTIONS

    kinds = set(ROUTES.values()) | set(STEPS.values()) | set(REQUESTS.values())
    assert {k for k in kinds if k.startswith(("merge", "pull", "squash", "auto_merge"))} <= TEST_ACTIONS
    root = Path(__file__).parents[1] / "hypergravity_server"
    sites = Counter()
    for file in root.rglob("*.py"):
        source = file.read_text()
        names = ("put_into", "bring_back", "start_batch", "land_branch", "merge_request",
                 "set_auto_merge", "lander.start", "_move_to", "checks_passed", "multi_checks_passed")
        if not any(name in source for name in names):
            continue
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Call):
                call = ast.unparse(node.func)
                for name in names:
                    if call.endswith("." + name):
                        sites[file.name, name] += 1
    assert sites == {
        ("api.py", "bring_back"): 1,  # Files
        ("external_mcp.py", "lander.start"): 1,
        ("git_api.py", "bring_back"): 1,
        ("groups.py", "land_branch"): 1,
        ("groups.py", "put_into"): 1,
        ("multi_state.py", "multi_checks_passed"): 1,
        ("night_report.py", "checks_passed"): 1,
        ("work.py", "checks_passed"): 2,
        ("work_api.py", "start_batch"): 1,
        ("work_landing.py", "put_into"): 2,
        ("work_multi_lander.py", "_move_to"): 4,
        ("work_requests.py", "merge_request"): 2,
        ("work_requests.py", "set_auto_merge"): 1,
        ("work_steps.py", "lander.start"): 2,
    }
    # Review every new aggregate pass display. Individual command results stay factual.
    import re

    project = root.parents[1]
    passed = re.compile(r"case \.passed|state == (?:\.passed|\"passed\")")
    screens = Counter(
        file.name
        for folder in ("shared", "mac/Hypergravity", "ios/Hypergravity")
        for file in (project / folder).rglob("*.swift")
        for _ in passed.finditer(file.read_text())
    )
    assert screens == {
        "MultiRepoScreens.swift": 4, "ChecksWork.swift": 2, "MainWork.swift": 1,
        "WorkFacts.swift": 2, "MultiRepo.swift": 3, "SureSheet.swift": 1,
    }


async def test_terminal_shows_both_sides_and_still_requires_confirmation() -> None:
    from io import StringIO
    from hypergravity_server.hyg.confirm import Review, Screen, NotConfirmed

    output = StringIO()
    view = dict(required=True, code="receipt", title="Merge?", facts=[], changed_tests=True,
                warning="Changed", comparison=[dict(path="gate.py", name="entry", before="deny()", after="allow()")])
    with pytest.raises(NotConfirmed):
        await Review(Screen(output, output), None, yes=True).ask(view, changed=False)
    assert "gate.py  entry\n- deny()\n+ allow()" in output.getvalue()
