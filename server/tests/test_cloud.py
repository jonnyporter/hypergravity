"""Only the stand-in may see a cloud command. Git fetch goes to a local repository."""

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from support.programs import python_program

from hypergravity_server.agents.programs import Place
from hypergravity_server.models import SessionSummary
from hypergravity_server.places import cloud
from hypergravity_server.work import work_of
from tests.test_work import CHOSEN, PASSED, facts
from tests.test_places_move import _git, _helper, _init_repo, _isolated_git_config

pytestmark = pytest.mark.usefixtures("_isolated_git_config")

_FAKE = r'''
import json, os, subprocess, sys
from pathlib import Path
args = sys.argv[1:]
root = Path(__file__).parent
if args == ["--help"]:
    print("--cloud")
elif args == ["auth", "status", "--json"]:
    print(json.dumps(dict(loggedIn=not (root / "out").exists(), authMethod="claude.ai")))
else:
    assert "ANTHROPIC_API_KEY" not in os.environ and "CCR_FORCE_BUNDLE" not in os.environ
    remote = "session_01HJKLMNOPQRSTUVWXYZ"
    if args[0] == "--cloud":
        assert len(args) == 2 and set(os.listdir()) == {".git"}
        def git(*a):
            return subprocess.check_output(["git", *a]).decode().strip()
        assert git("remote", "get-url", "origin") == "https://github.com/a/b.git"
        assert git("branch", "--show-current") == "main"
        assert git("rev-list", "--count", "--all") == "1"
        assert not git("ls-tree", "-r", "HEAD")
        print("View: https://claude.ai/code/" + remote + "?from=cli" if args[1] != "unknown" else "private output",
              file=sys.stderr if args[1] == "write tests" else sys.stdout)
        text = args[1]
    else:
        assert args == ["-p", "--cloud", remote, "--output-format", "json"]
        text = sys.stdin.read()
        print(json.dumps(dict(ok=True, session_id=remote if text != "wrong" else "other")))
    with (root / "calls").open("a") as f:
        print(json.dumps(text), file=f)
'''


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    remote = tmp_path / "remote"
    original = cloud.git_run.run

    async def offline(argv: list[str], *args: Any, **kwargs: Any) -> tuple[int, str, str]:
        if "fetch" in argv or "ls-remote" in argv:
            assert "origin" in argv
            argv = [str(remote) if x == "origin" else x for x in argv]
        return await original(argv, *args, **kwargs)

    monkeypatch.setattr(cloud.git_run, "run", offline)
    script = tmp_path / "fake.script"
    script.write_text(_FAKE)
    program = python_program(tmp_path / "fake", script)
    monkeypatch.setattr(cloud, "find_places", lambda *_: [Place(str(program))])
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-for-cloud")
    monkeypatch.setenv("CCR_FORCE_BUNDLE", "1")
    return tmp_path / "calls"


async def test_start_and_reconnect(tmp_path: Path, fake: Path) -> None:
    repo = _init_repo(tmp_path / "repo", origin="git@github.com:a/b.git")
    (repo / ".env").write_text("SECRET=privateValueFromFile123\n")
    (repo / "README.md").write_text("unsaved edits")
    _git(repo, "clone", "-q", str(repo), str(tmp_path / "remote"))
    project = dict(folder=str(repo))
    start = dict(**project, repository="a/b", branch="main", text="write tests")
    async with _helper(tmp_path) as (_, mac, _):
        info = (await mac.post("/api/cloud/list", json=project)).json()
        assert info["available"] and not info["agreed"]
        assert (await mac.post("/api/cloud/start", json=start)).status_code == 409
        for bad in [dict(branch="wrong"), dict(text="try privateValueFromFile123"),
                    dict(text="--help"), dict(repository="a/c")]:
            assert (await mac.post("/api/cloud/start", json=start | bad | {"agree": True})).status_code == 409
        invalid = await mac.post("/api/cloud/start", json=start | {"agree": True, "files": ["privateValueFromFile123"]})
        assert invalid.status_code == 422 and "privateValueFromFile123" not in invalid.text
        assert (await mac.get("/api/cloud/folders")).json() == []
        assert not fake.exists()
        item = (await mac.post("/api/cloud/start", json=start | {"agree": True})).json()
        assert item["remote"] == "session_01HJKLMNOPQRSTUVWXYZ", item
        send = dict(id=item["id"], text="finish")
        assert (await mac.post("/api/cloud/send", json=send)).json()["messages"] == ["write tests", "finish"]
        assert (await mac.post("/api/cloud/send", json=send | {"text": "wrong"})).status_code == 502
        assert (await mac.post("/api/cloud/send", json=send | {"text": "privateValueFromFile123"})).status_code == 409
    async with _helper(tmp_path) as (_, mac, _):
        (tmp_path / "out").touch()
        info = (await mac.post("/api/cloud/list", json=project)).json()
        assert not info["available"] and info["agreed"]
        assert info["sessions"][0]["messages"] == ["write tests", "finish"]
        assert (await mac.post("/api/cloud/start", json=start)).status_code == 409
        (tmp_path / "out").unlink()
        result = await mac.post("/api/cloud/start", json=start | {"text": "unknown"})
        assert result.json()["remote"] is None and "private output" not in result.text
        assert (await mac.get("/api/cloud/folders")).json() == [str(repo)]
        assert [json.loads(x) for x in fake.read_text().splitlines()] == ["write tests", "finish", "wrong", "unknown"]
        _git(repo, "add", "-f", ".env")
        _git(repo, "commit", "-qm", "tracked")
        _git(repo, "rm", "--cached", ".env")
        _git(repo, "commit", "-qm", "removed")
        project["inspect"] = True
        info = (await mac.post("/api/cloud/list", json=project)).json()
        assert info["commits"] == 2 and info["files"] == 1 and info["pushed"]
        assert (await mac.post("/api/cloud/start", json=start)).status_code == 200
        _git(repo, "remote", "set-url", "origin", "https://github.com/a/c.git")
        changed = (await mac.post("/api/cloud/list", json=project)).json()
        assert not changed["sessions"] and not changed["agreed"]
        assert (await mac.post("/api/cloud/send", json=send)).status_code == 409
        _git(repo, "remote", "set-url", "origin", "https://a:secret@github.com/a/b")
        assert not (await mac.post("/api/cloud/list", json=project)).json()["available"]


async def test_import_copy(tmp_path: Path, fake: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _init_repo(tmp_path / "repo", origin="https://github.com/a/b")
    remote = tmp_path / "remote"
    _git(repo, "clone", "-q", str(repo), str(remote))
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "local").write_text("only on this Mac")
    _git(repo, "add", "local")
    _git(repo, "commit", "-qm", "local only")
    (repo / "README.md").write_text("dirty")
    monkeypatch.setattr(cloud.git_work, "copies_folder", lambda: tmp_path / "copies")
    async with _helper(tmp_path) as (app, mac, _):
        start = dict(folder=str(repo), repository="a/b", branch="main", text="write tests", agree=True)
        item = (await mac.post("/api/cloud/start", json=start)).json()
        assert "heads" not in item

        async def candidates() -> list[dict[str, Any]]:
            result = await mac.post("/api/cloud/list", json=dict(folder=str(repo), inspect=True))
            return result.json()["sessions"][0]["candidates"]

        _git(remote, "checkout", "-qb", "claude/task")
        (remote / "new").write_text("hello")
        _git(remote, "add", "new")
        _git(remote, "commit", "-qm", "task")
        _git(remote, "branch", "another")
        found = await candidates()
        assert [c["name"] for c in found] == ["claude/task", "another"]
        assert found[0]["timestamp"] == int(_git(remote, "log", "-1", "--format=%ct"))
        _git(remote, "branch", "-d", "another")
        assert await candidates() == found
        bring = dict(id=item["id"], branch="claude/task", commit=found[0]["commit"])
        _git(remote, "commit", "--allow-empty", "-qm", "more work")
        assert (await mac.post("/api/cloud/bring", json=bring)).status_code == 409
        single = await candidates()
        assert len(single) == 1 and single[0]["commit"] == _git(remote, "rev-parse", "HEAD")
        bring["commit"] = single[0]["commit"]
        for bad in ["../bad", "main:main", "missing"]:
            assert (await mac.post("/api/cloud/bring", json=bring | {"branch": bad})).status_code == 409
        result = (await mac.post("/api/cloud/bring", json=bring)).json()
        assert result["copy_of"] == str(repo), result
        copy = Path(result["workspace_path"])
        assert _git(copy, "diff", "--name-only", "main...HEAD") == "new"
        assert (repo / "README.md").read_text() == "dirty" and not (repo / "new").exists()
        record = app.state.work.records[result["id"]]
        assert record.target == "main" and record.start == base
        assert record.tainted_by
        session = SessionSummary.model_validate(result)
        reviewed = record.model_copy(update={"facts": facts(files=1, open_files=0, commits=1)})
        work = work_of(session, reviewed, CHOSEN)
        assert work.changes and work.changes.files == 1
        assert work.next and work.next.do == "check"
        reviewed.facts = facts(files=1, open_files=0, commits=1, results=PASSED)
        checked = work_of(session, reviewed, CHOSEN)
        assert checked.next and checked.next.do == "land"
        assert not _git(repo, "for-each-ref", "refs/hypergravity/cloud")
        assert not (copy / "local").exists()
        assert (await mac.post("/api/cloud/bring", json=bring)).json()["id"] == result["id"]


async def test_before_first_start(tmp_path: Path, fake: Path) -> None:
    repo = _init_repo(tmp_path / "repo", origin="https://github.com/a/b")
    _git(repo, "clone", "-q", str(repo), str(tmp_path / "remote"))
    (repo / "old.key").write_text("test fixture")
    _git(repo, "add", "old.key")
    _git(repo, "commit", "-qm", "old")
    _git(repo, "rm", "old.key")
    _git(repo, "commit", "-qm", "remove")
    _git(repo, "checkout", "-qb", "unpublished")
    async with _helper(tmp_path) as (_, mac, _):
        project = dict(folder=str(repo), inspect=True)
        info = (await mac.post("/api/cloud/list", json=project)).json()
        assert info["warning"] and not info["pushed"] and info["commits"] == 2
        start = dict(folder=str(repo), branch="unpublished", repository="a/b", agree=True, text="write tests")
        assert (await mac.post("/api/cloud/start", json=start)).status_code == 409
        assert not fake.exists()
        _git(repo, "checkout", "main")
        start["branch"] = "main"
        assert (await mac.post("/api/cloud/start", json=start)).json()["remote"]


async def test_push_requires_review(tmp_path: Path, fake: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import AsyncMock

    repo = _init_repo(tmp_path / "repo", origin="https://github.com/a/b.git")
    push = AsyncMock(return_value="ok")
    monkeypatch.setattr(cloud.git_work, "push", push)
    async with _helper(tmp_path) as (_, mac, _):
        path = "/api/cloud/push"
        body = dict(folder=str(repo), branch="main", repository="a/b")
        assert (await mac.post(path, json=body)).status_code >= 400
        push.assert_not_called()
        headers = {"X-Hypergravity-Sure": "1"}
        review = await mac.post("/api/sure", json=dict(method="POST", path=path, body=body), headers=headers)
        headers["X-Hypergravity-Code"] = review.json()["code"]
        reply = await mac.post(path, json=body, headers=headers)
        assert reply.status_code == 200, reply.text
        assert push.await_args.kwargs["expected_tip"] == _git(repo, "rev-parse", "HEAD")
        assert push.await_args.kwargs["expected_remote"] == "github.com/a/b"
        assert (await mac.post(path, json=body, headers=headers)).status_code >= 400
        push.assert_awaited_once()


async def test_refresh_after_sleep(tmp_path: Path, fake: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    repo = _init_repo(tmp_path / "repo", origin="https://github.com/a/b")
    remote = tmp_path / "remote"
    _git(repo, "clone", "-q", str(repo), str(remote))
    now = 100
    monkeypatch.setattr(cloud, "time", SimpleNamespace(monotonic=lambda: now))
    heads = AsyncMock(wraps=cloud._heads)
    monkeypatch.setattr(cloud, "_heads", heads)
    async with _helper(tmp_path) as (_, mac, _):
        project = dict(folder=str(repo))
        start = dict(**project, repository="a/b", branch="main", text="write tests", agree=True)
        assert (await mac.post("/api/cloud/start", json=start)).status_code == 200
        heads.assert_awaited_once()

        async def read(inspect: bool) -> Any:
            reply = await mac.post("/api/cloud/list", json=dict(**project, inspect=inspect))
            assert "heads" not in reply.json()["sessions"][0]
            return reply.json()["sessions"][0]["candidates"]

        assert await read(False) is None
        heads.assert_awaited_once()
        assert await read(True) == []
        _git(remote, "commit", "--allow-empty", "-qm", "new tip")
        now += 59
        assert await read(True) == []
        assert heads.await_count == 2
        now += 3600
        assert await read(False) is None
        assert heads.await_count == 2
        assert await read(True) == [dict(name="main", commit=_git(remote, "rev-parse", "HEAD"),
                                         timestamp=int(_git(remote, "log", "-1", "--format=%ct")))]
        assert heads.await_count == 3
        assert not _git(repo, "for-each-ref", "refs/remotes")
        assert fake.read_text().splitlines() == ['"write tests"']


async def test_uncertain_launch(tmp_path: Path, fake: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _init_repo(tmp_path / "repo", origin="https://github.com/a/b")
    _git(repo, "clone", "-q", str(repo), str(tmp_path / "remote"))
    run = cloud._run
    limits = []

    async def timeout(folder: str, *args: str, **kwargs: Any) -> str:
        if "--cloud" in args:
            limits.append(kwargs["timeout"])
            raise TimeoutError
        return await run(folder, *args, **kwargs)

    monkeypatch.setattr(cloud, "_run", timeout)
    async with _helper(tmp_path) as (_, mac, _):
        start = dict(folder=str(repo), repository="a/b", branch="main", text="write tests", agree=True)
        receipt = (await mac.post("/api/cloud/start", json=start)).json()
        assert receipt["remote"] is None
        listing = await mac.post("/api/cloud/list", json=dict(folder=str(repo), inspect=True))
        assert listing.json()["sessions"] == [receipt | {"candidates": []}]
        assert limits == [120]
        assert not fake.exists()
