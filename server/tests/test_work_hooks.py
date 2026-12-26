"""Git approvals are for the hook that the person actually saw."""

import asyncio
import hashlib
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from office import Desk, Office, desk, git, office, own_surroundings  # noqa: F401
from test_work_landing import ends, worker

from hypergravity_server import git_work, words
from hypergravity_server.work_steps import StepRefused


def install(folder: Path, command: str) -> tuple[Path, str]:
    hook = folder / ".git/hooks/pre-commit"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text(f"#!/bin/sh\n{command}\n")
    hook.chmod(0o700)
    return hook, hashlib.sha256(hook.read_bytes()).hexdigest()


async def test_trust_only_the_reviewed_hook(office: Office) -> None:
    session = await worker(office)
    here = Path(session.workspace_path)
    ran = here / "build/ran"
    ran.parent.mkdir()
    hook, digest = install(office.repo, "echo yes >> build/ran")
    await office.do(session, "land")
    work = await office.until(session, lambda work: work.asks)
    assert work.asks and any(step.title == words.TRUST_HOOK for step in work.also)
    aid = work.asks.id
    approval = await office.desk.runner.db.get_approval(aid)
    assert approval and approval["hook_sha256"] == digest and approval["hook_name"] == hook.name
    with pytest.raises(StepRefused):
        await office.do(session, "always_allow", asks=aid, hook_sha256="b" * 64)
    before = hook.read_bytes()
    hook.write_text("exit 1\n")
    with pytest.raises(StepRefused):
        await office.do(session, "allow", asks=aid, hook_sha256=digest)
    assert not ran.exists()
    hook.write_bytes(before)
    await office.do(session, "always_allow", asks=aid, hook_sha256=digest)
    assert (await ends(office, session)).why == "in_main"
    assert ran.read_text() == "yes\n"
    chosen = office.projects.of(str(office.repo))
    assert chosen.approved_hooks == {hook.name: digest}
    assert not chosen.always_allowed
    install(office.repo, "echo changed >> build/ran")
    task = asyncio.create_task(office.keeper.git_options(session.id, str(here), git_work.COMMIT_HOOKS))
    work = await office.until(session, lambda work: work.asks)
    assert work.asks and work.asks.id != aid
    await office.do(session, "refuse", asks=work.asks.id)
    with pytest.raises(git_work.GitProblem):
        await task
    assert ran.read_text() == "yes\n"


async def test_one_hook_decision_does_not_block_on_the_step_lock(office: Office) -> None:
    session = await worker(office)
    hook, digest = install(office.repo, "exit 0")
    await office.keeper.taint(session.id, "issue 8")
    async with office.steps.lock_for(session.id):
        task = asyncio.create_task(office.keeper.git_options(session.id, session.workspace_path, git_work.COMMIT_HOOKS))
        work = await office.until(session, lambda work: work.asks)
        assert work.asks and all(step.do != "always_allow" for step in work.also)
        outcome = await office.desk.runner.resolve_approval(work.asks.id, "approve_hook", hook_sha256=digest)
        assert not outcome.ok
        async with asyncio.timeout(5):
            await office.do(session, "allow", asks=work.asks.id, hook_sha256=digest)
            assert await task == {"approved_hooks": {hook.name: digest}}
    assert not office.projects.of(str(office.repo)).approved_hooks


async def test_the_agent_write_and_commit_keep_the_prompt(office: Office, monkeypatch: pytest.MonkeyPatch) -> None:
    session = await office.desk.session("claude")
    wrote = AsyncMock(wraps=office.keeper.origins.wrote)
    landed = AsyncMock(wraps=office.keeper.origins.landed)
    monkeypatch.setattr(office.keeper.origins, "wrote", wrote)
    monkeypatch.setattr(office.keeper.origins, "landed", landed)
    await office.writes(session)
    await office.until(session, lambda w: w.next and w.next.do == "commit")
    assert wrote.await_count == 1
    args = wrote.await_args.args
    assert args[:2] == (session.id, "write") and args[4:] == ("hello.txt", b"", (Path(session.workspace_path) / "hello.txt").read_bytes())
    await office.do(session, "commit", message="Say hello")
    assert landed.await_args.args[:2] == (session.id, git(Path(session.workspace_path), "rev-parse", "HEAD"))


async def test_making_a_copy_does_not_launch_a_checkout_hook(office: Office) -> None:
    hook = office.repo / ".git/hooks/post-checkout"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\necho ran > hook-output\n")
    hook.chmod(0o700)
    copy = await office.copy()
    assert not (Path(copy.workspace_path) / "hook-output").exists()
