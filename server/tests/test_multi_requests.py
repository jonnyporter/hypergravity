"""One refusal must never rewrite another remote or silently publish a new head."""

import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from office import Desk, Office, desk, git, office, own_surroundings  # noqa: F401
from test_work_multi_lander import group, merge

from hypergravity_server import git_work, work_multi_requests
from hypergravity_server.git_run import GitProblem
from hypergravity_server.work_multi_requests import OpenAll, PushAll, WorkMultiRequests


async def test_two_local_remotes_with_a_refusal_and_a_stale_tip(office: Office, tmp_path: Path) -> None:
    session, repos = await group(office.keeper, tmp_path / "pool")
    requests = WorkMultiRequests(office.keeper)
    items = []
    for r in repos[:2]:
        here = Path(r.folder)
        git(here, "commit", "-qam", r.name)
        server = tmp_path / f"{r.id}.git"
        git(tmp_path, "init", "--bare", str(server))
        git(here, "remote", "add", "origin", str(server))
        items.append({"repo_id": r.id, "expected_tip": git(here, "rev-parse", "HEAD")})
    refused = tmp_path / "app.git/hooks/pre-receive"
    refused.write_text("#!/bin/sh\nexit 1\n")
    refused.chmod(0o700)
    api = tmp_path / "api.git"
    with pytest.raises(GitProblem):
        await requests.send(session, PushAll(repos=[items[0], {**items[1], "expected_tip": "stale"}]))
    assert not git(api, "branch")
    result = await requests.send(session, PushAll(repos=items))
    assert set(result["pushed"]) == {"api"} and set(result["refused"]) == {"app"}
    assert office.keeper.multi.latest[session.id].phase == "aborted"
    branch = git(Path(repos[0].folder), "branch", "--show-current")
    assert git(api, "rev-parse", branch) == items[0]["expected_tip"]
    assert not git(tmp_path / "app.git", "branch")


async def test_request_links_and_private_sibling_values(
    office: Office, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session, repos = await group(office.keeper, tmp_path / "pool")
    requests = WorkMultiRequests(office.keeper)
    inputs = []
    bodies = {}
    for r in repos[:2]:
        here = Path(r.folder)
        git(here, "commit", "-qam", r.name)
        git(here, "remote", "add", "origin", f"https://github.com/example/{r.id}")
        inputs.append({"repo_id": r.id, "title": f"Change {r.id}", "body": "Reviewed", "expected_tip": git(here, "rev-parse", "HEAD")})
    secret = "orange_turtle_spring_4242"
    Path(repos[1].path, ".env").write_text(f"MY_KEY={secret}\n")
    push = AsyncMock(return_value="pushed")
    monkeypatch.setattr(git_work, "push", push)

    refusing = True

    async def gh(folder: str, *cmd: str, body: str | None = None) -> str:
        name = Path(folder).name
        assert cmd[-2:] == ("--repo", f"github.com/example/{name}")
        if refusing and name == "app":
            raise GitProblem(secret)
        if cmd[0] == "view":
            return json.dumps({"body": "Reviewed", "headRefOid": git(Path(folder), "rev-parse", "HEAD")})
        if cmd[0] == "edit":
            bodies[name] = body
            return ""
        assert cmd[0] == "create" and body == "Reviewed"
        return f"https://github.com/example/{name}/pull/{1 if name == 'api' else 2}"

    monkeypatch.setattr(work_multi_requests, "_gh", gh)
    with pytest.raises(GitProblem):
        await requests.send(session, OpenAll(items=[{**inputs[0], "title": secret}, inputs[1]]))
    push.assert_not_awaited()
    first = await requests.send(session, OpenAll(items=inputs))
    assert set(first["opened"]) == {"api"} and set(first["failed"]) == {"app"}
    assert secret not in str(first) and not bodies and repos[0].request.number == 1
    refusing = False
    response = await requests.send(session, OpenAll(items=inputs))
    assert not response["failed"] and set(response["opened"]) == {"api", "app"}
    assert "#2 https://github.com/example/app/pull/2" in bodies["api"]
    assert "#1 https://github.com/example/api/pull/1" in bodies["app"]
    assert not office.keeper.is_tainted(session.id)


async def test_only_the_reviewed_merge_can_be_pushed_and_then_undo_is_blocked(
    office: Office, tmp_path: Path
) -> None:
    k = office.keeper
    session, repos = await group(k, tmp_path / "pool")
    requests = WorkMultiRequests(k)
    server = tmp_path / "api.git"
    git(tmp_path, "init", "--bare", str(server))
    git(Path(repos[0].folder), "remote", "add", "origin", str(server))
    merged = await merge(k, session, repos)
    assert merged.phase == "landed"
    tip = merged.prepared_merges["api"]
    response = await requests.send(session, PushAll(repos=[{"repo_id": "api", "expected_tip": tip}]))
    assert set(response["pushed"]) == {"api"}
    assert git(server, "rev-parse", "main") == tip
    with pytest.raises(GitProblem):
        await k.multi.undo(session, merged.landing_id, merged.prepared_merges, False)
    here = Path(repos[0].path)
    git(here, "commit", "--allow-empty", "-qm", "Not for the remote")
    later = git(here, "rev-parse", "main")
    with pytest.raises(GitProblem):
        await requests.send(session, PushAll(repos=[{"repo_id": "api", "expected_tip": later}]))
    assert git(server, "rev-parse", "main") == tip


async def test_local_path_with_a_host_name_cannot_open_a_request(
    office: Office, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session, repos = await group(office.keeper, tmp_path / "pool")
    api = Path(repos[0].folder)
    git(api, "commit", "-qam", "Local")
    git(api, "remote", "add", "origin", "github.com/example/api.git")
    push = AsyncMock()
    gh = AsyncMock()
    monkeypatch.setattr(git_work, "push", push)
    monkeypatch.setattr(work_multi_requests, "_gh", gh)
    with pytest.raises(GitProblem):
        await WorkMultiRequests(office.keeper).send(session, OpenAll(items=[
            {"repo_id": "api", "title": "Review", "expected_tip": git(api, "rev-parse", "HEAD")}
        ]))
    push.assert_not_awaited()
    gh.assert_not_awaited()
