"""A serious step needs its own decision, even on an otherwise trusted project."""

import asyncio
from pathlib import Path
from typing import Any

import pytest
from test_agents import desk  # noqa: F401
from test_work_taint import Rig, rig  # noqa: F401
from test_taint_enforcement import _assistant_message, _tool_call

from hypergravity_server import agent
from hypergravity_server.agents.turn import AgentTurn
from hypergravity_server.stakes.serious import serious

ORDINARY = """pwd
ls -la
cat README
head file
tail file
rg needle
grep needle file
find . -name foo
wc -l file
sed -n 1p file
awk '{print $1}' file
echo hello
printf hello
git status
git diff
git diff --cached
git log -1
git show HEAD
git rev-parse HEAD
git add .
git commit -m work
git checkout -b topic
git switch -c topic
git branch topic
git switch -c topic && git commit -m work
git -C shared switch -c topic && git -C shared commit -m work
npm install --prod
dotnet publish
gh pr list
git push --dry-run
git push -h
git push -n origin
git push origin main --dry-run
npm publish --dry-run
git fetch origin +refs/heads/*:refs/remotes/origin/*
git branch -a
git fetch origin
git rebase main
npm install
npm ci
npm test
npm run build
npm run lint
npx prettier --write .
yarn install
pnpm install
pnpm test
python -m pytest
python3 -m unittest
pip install -e .
uv sync
uv run pytest
ruff check .
ruff format .
black .
swift build
swift test
cargo build
cargo test
cargo fmt
go test ./...
go build .
make
make test
cmake --build build
./build.sh
sh build.sh
env CI=true npm test
sh -c 'git status && git diff'
echo $(pwd)
git -C . commit -m work""".splitlines()

SERIOUS = """git push
git push --force
git push . HEAD:main
git update-ref refs/heads/main HEAD
git branch -f main HEAD
git branch -C feature release
git fetch . HEAD:release
git fetch origin +refs/heads/topic:refs/heads/release
git -C . push
git -C shared commit -m edit
git -C shared merge feature
git -C shared rebase feature
git switch main && git commit -m work
git switch release && git merge feature
cd shared && git commit -m work
git checkout -B main
git switch -C main
git clean -fd
git reset --hard
git ship
git -c alias.ship=push ship
gh pr merge 2
gh pr close 3
npm publish
cargo publish
twine upload dist/file
python -m twine upload file
docker push image
firebase deploy
vercel --prod
fly deploy
npm run deploy
kubectl apply -f config
terraform apply
rm notes
rm -rf notes
kill 123
kill -9 321
pkill server
killall app
sh -c 'git push'
true && git push
echo $(git push)
echo origin | xargs git push
env CI=true git push
./ship.sh
bash ship.sh
git fetch . HEAD:main""".splitlines()


def project(root: Path) -> None:
    for base, branch in [(root, "feature"), (root / "shared", "main")]:
        git = base / ".git"
        git.mkdir(parents=True)
        (git / "HEAD").write_text("ref: refs/heads/" + branch + "\n")
        (git / "config").write_text("[alias]\n ship = push origin\n")
    (root / "notes").write_text("only copy")
    for name, body in [("ship", "git push"), ("build", "npm test")]:
        script = root / (name + ".sh")
        script.write_text("#!/bin/sh\n" + body + "\n")
        script.chmod(0o755)


def test_effects(tmp_path: Path) -> None:
    project(tmp_path)
    assert len(ORDINARY) >= 60 and len(SERIOUS) >= 40
    assert not [c for c in ORDINARY if serious(c, str(tmp_path))]
    assert not [c for c in SERIOUS if not serious(c, str(tmp_path))]


@pytest.mark.parametrize("provider", ["local", "claude", "codex", "antigravity"])
async def test_auto_needs_a_person(rig: Rig, provider: str, monkeypatch: pytest.MonkeyPatch) -> None:
    session = await rig.session(agent_id=provider, agent_mode="auto", sandbox_policy="unrestricted")
    runner = rig.desk.runner
    command = "git push origin main"
    if provider != "local":
        await rig.projects.change(rig.keeper.project_of(session), always_allowed=[command])
    args = {"command": command}

    consent = False

    async def never_run(*args: Any, **kwargs: Any) -> Any:
        if consent:
            return agent.ToolExecutionResult(output="ok")
        pytest.fail("ran before consent")

    monkeypatch.setattr(agent, "execute_tool_detailed", never_run)
    if provider == "local":
        tc = _tool_call("run_command", args)
        msg = await _assistant_message(runner, session, tc)
        step = runner._execute_single_tool_call(session_id=session.id, run_id="r", assistant_msg=msg, tc=tc)
    else:
        turn = AgentTurn(runner, session, "r")
        await turn.step("step", "run_command", args)
        step = turn.may("step", command=command)
    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(step)
        await rig.desk.until(lambda: rig.desk.event("approval_required"), "approval")
        approval, = await runner.db.list_pending_approvals(session.id)
        if provider == "local":
            assert not approval.serious and rig.keeper._may_always(session.id, approval)
            consent = True
            assert (await runner.resolve_approval(approval.id, "approve_always")).ok
            assert runner.is_always_allowed(session, command)
            return
        assert approval.serious and not rig.keeper._may_always(session.id, approval)
        assert (await runner.resolve_approval(approval.id, "approve_always")).status == "invalid"
        assert (await runner.resolve_approval(approval.id, "reject")).ok


@pytest.mark.parametrize("provider", ["local", "claude", "codex", "antigravity"])
async def test_auto_commands(rig: Rig, provider: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / provider
    session = await rig.session(root, agent_id=provider, agent_mode="auto", sandbox_policy="unrestricted")
    project(root)
    runner = rig.desk.runner
    expected = SERIOUS
    if provider == "local":
        expected = [c for c in SERIOUS if c.startswith((
            "git push --force", "git push . HEAD:main", "gh pr merge", "npm publish", "cargo publish",
            "twine upload", "python -m twine", "docker push", "firebase deploy", "vercel --prod",
            "fly deploy", "npm run deploy", "kubectl apply", "terraform apply", "kill", "pkill",
        ))]
    executed = []

    class Asked(Exception):
        pass

    def question(approval: Any, **kwargs: Any) -> None:
        assert approval.serious == (provider != "local")
        raise Asked

    async def fake_exec(workspace: Any, name: str, args: dict[str, Any], **kwargs: Any) -> Any:
        executed.append(args["command"])
        return agent.ToolExecutionResult(output="ok")

    monkeypatch.setattr(runner.approvals, "register", question)
    monkeypatch.setattr(agent, "execute_tool_detailed", fake_exec)
    for command in ORDINARY + SERIOUS:
        args = {"command": command}
        try:
            if provider == "local":
                tc = _tool_call("run_command", args)
                msg = await _assistant_message(runner, session, tc)
                await runner._execute_single_tool_call(session_id=session.id, run_id="r", assistant_msg=msg, tc=tc)
                assert tc.status == "completed", command
            else:
                turn = AgentTurn(runner, session, "r")
                await turn.step("step", "run_command", args)
                assert await turn.may("step", command=command), command
        except Asked:
            assert command in expected, command
        else:
            assert command not in expected, command
    if provider == "local":
        assert executed == [c for c in ORDINARY + SERIOUS if c not in expected]


@pytest.mark.parametrize(("command", "allowed"), [("rm -rf dist && pytest", False), ("npm test", True)])
async def test_command_suggestions_follow_decisions(rig: Rig, command: str, allowed: bool) -> None:
    session = await rig.session()
    approval, _ = await rig.ask(session, "run_command", {"command": command}, command=command, sandboxed=True)
    shown = (await rig.work(session)).model_dump(mode="json")
    assert shown["asks"]["at_stake"] == (not allowed)
    assert any(step["do"] == "always_allow" for step in shown["also"]) == allowed
    assert (await rig.desk.runner.resolve_approval(approval.id, "reject")).ok
