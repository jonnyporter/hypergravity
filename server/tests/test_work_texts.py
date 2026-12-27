"""Commit, branch, and pull request text drafting, style learning, and secret scrubbing."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from office import git, make_repo, own_surroundings

from hypergravity_server.agents.checks import AgentInfo, AgentModel
from hypergravity_server.db import Database
from hypergravity_server.files.net import Nets
from hypergravity_server.git_run import GitProblem
from hypergravity_server.lmstudio import StreamEvent
from hypergravity_server.models import ChatMessage, SessionSummary
from hypergravity_server.projects import Projects
from hypergravity_server.work_texts import WorkTexts, _cheap_model, learn_style

__all__ = ["own_surroundings"]


def _session(folder: Path, *, title: str = "Add rate limit headers", agent_id: str = "codex", copy_of: Path | None = None) -> SessionSummary:
    return SessionSummary(
        id="s1",
        title=title,
        workspace_path=str(folder),
        copy_of=str(copy_of) if copy_of else None,
        agent_id=agent_id,
        model_id="default",
        created_at="2026-12-25T10:00:00Z",
        updated_at="2026-12-25T10:00:00Z",
    )


def _snapshot(repo: Path) -> dict[str, Any]:
    return {
        "head": git(repo, "rev-parse", "HEAD"),
        "branch": git(repo, "symbolic-ref", "--short", "HEAD"),
        "branches": git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads"),
        "status": git(repo, "status", "--porcelain"),
    }


class _FakeLM:
    def __init__(self, loaded: list[str], reply: str | Exception) -> None:
        self._loaded = loaded
        self._reply = reply
        self.forgotten: list[str] = []
        self.turns: list[str] = []
        self.prompts: list[list[dict[str, Any]]] = []

    async def forget(self, conversation: str) -> None:
        self.forgotten.append(conversation)

    async def get_loaded_models(self) -> list[str]:
        return list(self._loaded)

    async def stream_chat_completion(self, **kwargs: Any) -> AsyncIterator[StreamEvent]:
        self.turns.append(kwargs.get("conversation", ""))
        self.prompts.append(kwargs["messages"])
        if isinstance(self._reply, Exception):
            raise self._reply
        yield StreamEvent(kind="content_delta", text=self._reply)
        yield StreamEvent(kind="done", finish_reason="stop")


class _FakeDriver:
    def __init__(self, reply: str | Exception, agent_id: str, model_id: str, holder: dict[str, Any]) -> None:
        self._reply = reply
        self._agent_id = agent_id
        self._model_id = model_id
        self._holder = holder
        self._turn: Any = None
        self.ref: str | None = None

    async def open(self) -> None:
        self._holder["opened"] = True

    async def prompt(self, text: str, images: list[str]) -> Any:
        await self._turn._runner._wait_pending_taint(self._turn.session.id)
        assert self._turn._runner.tainted_by(self._turn.session.id)
        assert not await self._turn.approve_outer_proxy_call("command")
        assert (await self._turn.call_proxy_tool("run_command", {}))[1]
        self._holder["prompt"] = text
        self._holder["images"] = images
        self._holder["may_run"] = await self._turn.may("t1", command="git commit -m bad")
        if isinstance(self._reply, Exception):
            raise self._reply
        await self._turn.say(self._reply)

        class _End:
            outcome = "completed"
            detail = None

        return _End()

    async def close(self) -> None:
        self._holder["closed"] = True
        self._holder["cwd_exists_at_close"] = Path(self._holder["cwd"]).exists()


class _FakeAgents:
    def __init__(self, infos: list[AgentInfo], reply: str | Exception) -> None:
        self._infos = infos
        self._reply = reply
        self.calls: list[dict[str, Any]] = []

    def infos(self) -> list[AgentInfo]:
        return list(self._infos)

    async def driver(self, agent_id: str, turn: Any, ref: str | None) -> _FakeDriver:
        call: dict[str, Any] = {
            "session_id": turn.session.id,
            "agent_id": agent_id,
            "model_id": turn.session.model_id,
            "agent_mode": turn.session.agent_mode,
            "sandbox_policy": turn.session.sandbox_policy,
            "cwd": turn.folder,
            "ref": ref,
        }
        self.calls.append(call)
        drv = _FakeDriver(self._reply, agent_id, turn.session.model_id, call)
        drv._turn = turn
        return drv


def _commit_many(repo: Path, messages: list[str]) -> None:
    target = repo / "log.txt"
    for idx, msg in enumerate(messages):
        target.write_text(f"{idx}\n")
        git(repo, "add", "log.txt")
        git(repo, "commit", "-qm", msg)


async def test_learns_conventional_and_branch_styles(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "conv")
    _commit_many(repo, ["feat(api): add limits", "fix(router): handle empty ip", "chore: tidy config", "feat(auth): check token"])
    git(repo, "branch", "feat/limits")
    git(repo, "branch", "feat/cache")
    git(repo, "branch", "fix/empty-ip")
    template = repo / ".github" / "pull_request_template.md"
    template.parent.mkdir(parents=True)
    template.write_text("## Summary\n<!-- Describe changes -->\n\n## Checklist\n- [ ] Tests pass\n")

    style = await learn_style(repo)
    assert style.conventional is True
    assert style.commit_prefixes[0] == "feat"
    assert style.uses_scope is True
    assert style.uses_typed_branches is True
    assert style.branch_style == "<type>/<slug>"
    assert style.pr_template is not None and "## Checklist" in style.pr_template

    custom = await learn_style(repo, branch_style="sam/")
    assert (custom.branch_prefix, custom.branch_style, custom.uses_typed_branches) == ("sam/", "sam/<slug>", False)
    plain = await learn_style(repo, branch_style="plain")
    assert (plain.branch_prefix, plain.branch_style) == ("", "<slug>")


async def test_learns_non_conventional_branches_and_ignores_outside_symlink_template(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "plain")
    _commit_many(repo, ["add login form", "fix empty password check", "update readme"])
    git(repo, "branch", "sam/login")
    git(repo, "branch", "sam/billing")
    outside = tmp_path / "outside.md"
    outside.write_text("SECRET TEMPLATE")
    link = repo / ".github" / "pull_request_template.md"
    link.parent.mkdir(parents=True)
    link.symlink_to(outside)

    style = await learn_style(repo)
    assert style.conventional is False
    assert style.lowercase_commits is True
    assert (style.branch_prefix, style.branch_style) == ("sam/", "sam/<slug>")
    assert style.pr_template is None

    gitlab = make_repo(tmp_path / "gitlab")
    git(gitlab, "branch", "add-login")
    git(gitlab, "branch", "fix-crash")
    mr_template = gitlab / ".gitlab" / "merge_request_templates" / "Default.md"
    mr_template.parent.mkdir(parents=True)
    mr_template.write_text("## Description\n\n## Tests\n- [ ] Unit tests\n")
    gitlab_style = await learn_style(gitlab)
    assert (gitlab_style.branch_prefix, gitlab_style.branch_style) == ("", "<slug>")
    assert gitlab_style.pr_template is not None and "## Tests" in gitlab_style.pr_template


async def test_drafts_with_local_model_first(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    (repo / "a.txt").write_text("updated\n")
    lm = _FakeLM(
        loaded=["qwen-local"],
        reply='```json\n{"title": "Add rate limits.", "body": "Limits each IP to 10 requests."}\n```',
    )
    agents = _FakeAgents(
        [AgentInfo(id="claude", name="Claude Code", state="ready", models=[AgentModel(id="haiku", name="Haiku")])],
        reply='{"title": "Should not be used", "body": ""}',
    )
    drafter = WorkTexts(lmstudio=lm, agents=agents, nets=Nets())  # type: ignore[arg-type]
    before = _snapshot(repo)
    preview = await drafter.draft(_session(repo), "commit", git_only=True)
    assert preview.source == "git" and not lm.prompts and not agents.calls
    draft = await drafter.draft(_session(repo), "commit")
    assert draft.source == "local"
    assert draft.title == "Add rate limits"
    assert draft.body == "Limits each IP to 10 requests."
    assert len(lm.prompts) == 1
    assert agents.calls == []
    assert _snapshot(repo) == before


async def test_falls_back_to_cheapest_ready_agent_in_ask_mode(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    (repo / "a.txt").write_text("updated\n")
    lm = _FakeLM(loaded=["qwen-local"], reply=RuntimeError("model stopped"))
    agents = _FakeAgents(
        [
            AgentInfo(id="codex", name="Codex", state="ready", models=[AgentModel(id="default", name="Default")]),
            AgentInfo(
                id="claude",
                name="Claude Code",
                state="ready",
                models=[AgentModel(id="opus", name="Opus"), AgentModel(id="haiku", name="Haiku")],
            ),
        ],
        reply=json.dumps({"title": "Rate limit headers", "body": ""}),
    )
    drafter = WorkTexts(lmstudio=lm, agents=agents, nets=Nets())  # type: ignore[arg-type]
    before = _snapshot(repo)
    draft = await drafter.draft(_session(repo, agent_id="codex"), "branch")
    assert draft.source == "agent"
    assert draft.title == "hyg/rate-limit-headers"
    assert draft.body == ""
    assert len(agents.calls) == 1
    call = agents.calls[0]
    assert (call["agent_id"], call["model_id"]) == ("claude", "haiku")
    assert (call["agent_mode"], call["sandbox_policy"]) == ("ask", "read_only")
    assert call["cwd"] != str(repo)
    assert call["may_run"] is False
    assert call["closed"] is True
    assert _snapshot(repo) == before


@pytest.mark.parametrize(
    ("models", "cheapest"),
    [
        (["gemini-4-neon-xhigh", "gemini-4-helium"], "gemini-4-helium"),
        (["gemini-4-neon-xhigh"], None),
        (["gpt-6.3-astra", "gpt-6-luna", "gpt-6.3-astra-mini"], "gpt-6.3-astra-mini"),
        (["gpt-6.3-astra", "gpt-6-luna", "older gpt-5-mini"], "gpt-6-luna"),
        (["claude-opus-5-6", "older claude-haiku-4", "claude-haiku-5-5"], "claude-haiku-5-5"),
    ],
)
def test_a_large_model_never_passes_for_a_cheap_one(models: list[str], cheapest: str | None) -> None:
    listed = [AgentModel(id=name.removeprefix("older "), name=name, is_older=name.startswith("older ")) for name in models]
    assert _cheap_model(AgentInfo(id="a", name="A", state="ready", models=listed)) == cheapest


async def test_git_fallback_matches_repo_style_and_fills_pr_template(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    _commit_many(repo, ["feat: init api", "fix: validate port", "feat: add logger"])
    template = repo / ".github" / "pull_request_template.md"
    template.parent.mkdir(parents=True)
    template.write_text("## Summary\n<!-- fill in -->\n\n## Verification\n- [ ] Checked\n")
    git(repo, "add", ".github")
    git(repo, "commit", "-qm", "chore: add pr template")
    git(repo, "checkout", "-qb", "feat/rate-limits")
    (repo / "a.txt").write_text("limit = 10\n")
    git(repo, "commit", "-qam", "fix: handle missing client IP")

    drafter = WorkTexts(nets=Nets())
    before = _snapshot(repo)
    pr = await drafter.draft(_session(repo, title="Fix missing client IP"), "pull_request")
    assert pr.source == "git"
    assert pr.title == "fix: handle missing client IP"
    assert "- fix: handle missing client IP" in pr.body
    assert "## Verification" in pr.body and "- [ ] Checked" in pr.body
    assert _snapshot(repo) == before

    (repo / "b.txt").write_text("more\n")
    before_dirty = _snapshot(repo)
    commit = await drafter.draft(_session(repo, title="Fix missing client IP"), "commit")
    assert commit.source == "git"
    assert commit.title == "fix: missing client IP"
    assert "b.txt" in commit.body

    branch = await drafter.draft(_session(repo, title="Handle missing client IP"), "branch")
    assert branch.source == "git"
    assert branch.title == "hyg/handle-missing-client-ip"
    assert branch.body == ""

    class _ConfiguredProjects:
        def of(self, path: str) -> Any:
            return type("_Project", (), {"branch_style": "team/"})()

    custom_drafter = WorkTexts(nets=Nets(), projects=_ConfiguredProjects())  # type: ignore[arg-type]
    custom_branch = await custom_drafter.draft(_session(repo, title="Handle missing client IP"), "branch")
    assert custom_branch.title == "team/handle-missing-client-ip"
    assert _snapshot(repo) == before_dirty


async def test_scrubs_env_values_and_user_secrets_before_model_and_in_output(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    env_secret = "custompassphrase99"
    user_secret = "sk_live_51HabcDEF987654321"
    log_secret = "ghp_1234567890abcdefghijkl"
    (repo / ".env").write_text(f"APP_TOKEN={env_secret}\n")
    git(repo, "add", "-f", ".env")
    git(repo, "commit", "-qm", f"add config with {log_secret}")
    (repo / ".env").write_text(f"APP_TOKEN={env_secret}\nEXTRA_KEY=anothersecretvalue42\n")
    (repo / "a.txt").write_text(f"note = {env_secret}\n")

    db = Database(tmp_path / "test.db")
    await db.init()
    session = await db.create_session(
        title=f"Rotate {env_secret} and {user_secret}",
        workspace_path=str(repo),
        agent_id="local",
        model_id="default",
    )
    await db.add_message(
        ChatMessage(
            id="m1",
            session_id=session.id,
            role="user",
            content=f"Please rotate {user_secret} and {env_secret}",
            created_at="2026-12-25T10:00:00Z",
        )
    )

    nets = Nets()
    assert not nets.knows(session.id)
    lm = _FakeLM(
        loaded=["qwen-local"],
        reply=json.dumps(
            {
                "title": f"Rotate {env_secret} and {user_secret}",
                "body": f"Updated {env_secret} plus anothersecretvalue42 and {user_secret}",
            }
        ),
    )
    drafter = WorkTexts(db=db, lmstudio=lm, nets=nets)  # type: ignore[arg-type]
    before = _snapshot(repo)
    for kind in ("commit", "branch", "pull_request"):
        draft = await drafter.draft(session, kind)
        combined = f"{draft.title}\n{draft.body}"
        for secret in (env_secret, "anothersecretvalue42", user_secret, log_secret):
            assert secret not in combined
        if kind == "branch":
            assert "hidden" not in draft.title
            assert ".." not in draft.title

    assert nets.knows(session.id)
    sent_text = json.dumps(lm.prompts)
    for secret in (env_secret, "anothersecretvalue42", user_secret, log_secret):
        assert secret not in sent_text
    assert _snapshot(repo) == before


async def test_handles_empty_repo_subfolder_and_missing_or_non_git_folders(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    git(empty, "init", "-q")
    (empty / "first.py").write_text("x = 1\n")
    drafter = WorkTexts(nets=Nets())
    commit = await drafter.draft(_session(empty, title="Initial files"), "commit")
    assert commit.source == "git" and commit.title == "Initial files"
    assert git(empty, "status", "--porcelain") == "?? first.py"

    repo = make_repo(tmp_path / "parent")
    sub = repo / "sub"
    sub.mkdir()
    (sub / "renamed.txt").write_text("line\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Add file")
    git(repo, "mv", "sub/renamed.txt", "sub/moved.txt")
    sub_draft = await drafter.draft(_session(sub, title="New session"), "commit")
    assert sub_draft.source == "git"
    assert "moved.txt" in sub_draft.title

    plain = tmp_path / "no-git"
    plain.mkdir()
    with pytest.raises(GitProblem):
        await drafter.draft(_session(plain), "commit")

    missing = tmp_path / "gone"
    called: list[str] = []

    class _SpyNets(Nets):
        async def begin(self, session_id: str, *folders: str) -> None:
            called.extend(folders)

    spy = _SpyNets()
    with pytest.raises(GitProblem):
        await WorkTexts(nets=spy).draft(_session(missing), "commit")
    assert called == []


async def test_never_commits_or_pushes_to_remote(tmp_path: Path) -> None:
    server = tmp_path / "server.git"
    server.mkdir()
    git(server, "init", "-q", "--bare")
    repo = make_repo(tmp_path / "repo")
    git(repo, "remote", "add", "origin", str(server))
    git(repo, "push", "-qu", "origin", "main")
    git(repo, "checkout", "-qb", "hyg/work")
    (repo / "a.txt").write_text("local change\n")
    before = _snapshot(repo)
    remote_before = git(server, "for-each-ref", "--format=%(refname) %(objectname)")

    projects = Projects(Database(tmp_path / "p.db"))
    drafter = WorkTexts(nets=Nets(), projects=projects)
    for kind in ("commit", "branch", "pull_request"):
        draft = await drafter.draft(_session(repo, title="Draft work"), kind)
        assert draft.title and draft.source == "git"

    assert _snapshot(repo) == before
    assert git(server, "for-each-ref", "--format=%(refname) %(objectname)") == remote_before


async def test_secret_branch_prefixes_and_post_format_branch_scrubbing(tmp_path: Path) -> None:
    env_secret = "custompassphrase99"
    token_branch_secret = "ghp_1234567890abcdefghijkl"
    repo = make_repo(tmp_path / "repo")
    (repo / ".env").write_text(f"APP_TOKEN={env_secret}\nAPI_TOKEN=rate-limit-headers\n")
    git(repo, "branch", f"{env_secret}/a")
    git(repo, "branch", f"{env_secret}/b")
    git(repo, "branch", f"{token_branch_secret}/c")

    nets = Nets()
    await nets.begin("s1", str(repo))
    style = await learn_style(repo, session_id="s1", nets=nets)
    assert style.branch_prefix == "hyg/"
    assert style.branch_style == "hyg/<slug>"
    assert env_secret not in json.dumps(style.model_dump())
    assert token_branch_secret not in json.dumps(style.model_dump())

    bad_override = await learn_style(repo, branch_style=f"{env_secret}/", session_id="s1", nets=nets)
    assert bad_override.branch_prefix == "hyg/"

    lm = _FakeLM(loaded=["qwen-local"], reply=RuntimeError("offline"))
    drafter = WorkTexts(lmstudio=lm, nets=Nets())  # type: ignore[arg-type]
    branch = await drafter.draft(_session(repo, title="Add rate limit headers"), "branch")
    assert branch.title == "hyg/add"
    assert "hidden" not in branch.title and "rate-limit-headers" not in branch.title
    assert env_secret not in json.dumps(lm.prompts)
    assert token_branch_secret not in json.dumps(lm.prompts)

    plain = make_repo(tmp_path / "plain")
    git(plain, "branch", "add-one")
    git(plain, "branch", "fix-two")
    plain_branch = await WorkTexts(nets=Nets()).draft(_session(plain, title="sk live 51HabcDEF"), "branch")
    assert plain_branch.title == "changes"
    assert ".." not in plain_branch.title and "sk-live" not in plain_branch.title


async def test_scrubs_before_truncating_and_skips_renamed_secret_files(tmp_path: Path) -> None:
    env_secret = "custompassphrase99"
    repo = make_repo(tmp_path / "repo")
    (repo / ".env").write_text(f"APP_TOKEN={env_secret}\n")
    (repo / "big.txt").write_text("x\n")
    (repo / "secrets.json").write_text(f'{{"api_key": "{env_secret}"}}\n')
    git(repo, "add", "-f", "big.txt", "secrets.json")
    git(repo, "commit", "-qm", "Add tracked files")

    # Place the secret across the 8,000-character diff cap.
    padding = "a" * 7920 + "\n"
    (repo / "big.txt").write_text(padding + f"note = {env_secret}\n")
    git(repo, "mv", "secrets.json", "config.json")
    template = repo / ".github" / "pull_request_template.md"
    template.parent.mkdir(parents=True)
    template.write_text(("## Summary\n" + "w " * 1995) + f"{env_secret}\n")

    lm = _FakeLM(loaded=["qwen-local"], reply='{"title": "Update files", "body": ""}')
    drafter = WorkTexts(lmstudio=lm, nets=Nets())  # type: ignore[arg-type]
    await drafter.draft(_session(repo, title="Update files"), "commit")
    sent = json.dumps(lm.prompts)
    assert "custompassp" not in sent
    assert "config.json" not in sent.split("<diff>", 1)[1] if "<diff>" in sent else True
    assert env_secret not in sent

    # Oversized PR template is skipped instead of truncated mid-secret.
    template.write_text("a" * 16_380 + f" {env_secret}")
    nets = Nets()
    await nets.begin("s1", str(repo))
    assert (await learn_style(repo, session_id="s1", nets=nets)).pr_template is None

    # Rename without .env knowledge still omits secret JSON contents from the diff.
    renamed_only = make_repo(tmp_path / "renamed")
    (renamed_only / "secrets.json").write_text('{"api_key": "unlistedsecretvalue99"}\n')
    git(renamed_only, "add", "-f", "secrets.json")
    git(renamed_only, "commit", "-qm", "Add secrets")
    git(renamed_only, "mv", "secrets.json", "config.json")
    lm2 = _FakeLM(loaded=["qwen-local"], reply='{"title": "Rename config", "body": ""}')
    await WorkTexts(lmstudio=lm2, nets=Nets()).draft(_session(renamed_only, title="Rename config"), "commit")  # type: ignore[arg-type]
    assert "unlistedsecretvalue99" not in json.dumps(lm2.prompts)


@pytest.mark.parametrize(
    "reply",
    [
        '```json\n{"title": "fix: handle empty IP",}\n```',
        '{\n"title": "fix: handle empty IP",\n"body": "Oops",\n}',
        "I cannot access the repository.",
    ],
)
async def test_parse_draft_rejects_malformed_json_and_refusals(tmp_path: Path, reply: str) -> None:
    repo = make_repo(tmp_path / "repo")
    (repo / "a.txt").write_text("change\n")
    lm = _FakeLM(loaded=["qwen-local"], reply=reply)
    drafter = WorkTexts(lmstudio=lm, nets=Nets())  # type: ignore[arg-type]
    draft = await drafter.draft(_session(repo, title="Handle empty IP"), "branch")
    assert draft.source == "git"
    assert draft.title == "hyg/handle-empty-ip"


async def test_extracts_fenced_json_with_surrounding_braces(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    (repo / "a.txt").write_text("change\n")
    reply = 'Here is the draft:\n```json\n{"title": "fix: foo", "body": "ok"}\n```\nNote: {docs}'
    lm = _FakeLM(loaded=["qwen-local"], reply=reply)
    drafter = WorkTexts(lmstudio=lm, nets=Nets())  # type: ignore[arg-type]
    draft = await drafter.draft(_session(repo, title="Foo"), "commit")
    assert (draft.source, draft.title, draft.body) == ("local", "fix: foo", "ok")


async def test_base_ref_prefers_origin_main_when_local_main_is_stale(tmp_path: Path) -> None:
    server = tmp_path / "server.git"
    server.mkdir()
    git(server, "init", "-q", "--bare")
    repo = make_repo(tmp_path / "repo")
    git(repo, "remote", "add", "origin", str(server))
    git(repo, "push", "-qu", "origin", "main")
    stale_local = git(repo, "rev-parse", "HEAD")

    git(repo, "checkout", "-qb", "upstream-work")
    _commit_many(repo, ["upstream one", "upstream two"])
    git(repo, "push", "-q", "origin", "HEAD:refs/heads/main")
    git(repo, "fetch", "-q", "origin", "main")
    git(repo, "checkout", "-qb", "hyg/fix")
    (repo / "a.txt").write_text("only fix\n")
    git(repo, "commit", "-qam", "Fix only this")
    git(repo, "branch", "-f", "main", stale_local)

    pr = await WorkTexts(nets=Nets()).draft(_session(repo, title="Ignored title"), "pull_request")
    assert pr.source == "git"
    assert pr.title == "Fix only this"
    assert "upstream one" not in pr.body and "upstream two" not in pr.body


async def test_merge_commit_uses_merge_message_and_diff(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    git(repo, "checkout", "-qb", "topic")
    (repo / "feature.py").write_text("value = 1\n")
    git(repo, "add", "feature.py")
    git(repo, "commit", "-qm", "Add feature")
    git(repo, "checkout", "-q", "main")
    (repo / "b.txt").write_text("bump\n")
    git(repo, "commit", "-qam", "chore: bump version")
    git(repo, "merge", "-q", "--no-ff", "topic", "-m", "Merge topic into main")

    lm = _FakeLM(loaded=["qwen-local"], reply=RuntimeError("offline"))
    draft = await WorkTexts(lmstudio=lm, nets=Nets()).draft(_session(repo), "commit")  # type: ignore[arg-type]
    assert draft.source == "git"
    assert draft.title == "Merge topic into main"
    assert "feature.py" in draft.body
    assert "feature.py" in json.dumps(lm.prompts)
    assert "chore: bump version" not in draft.title


async def test_agent_closes_before_temp_cwd_is_removed(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    (repo / "a.txt").write_text("changed\n")
    info = AgentInfo(id="claude", name="Claude Code", state="ready", models=[AgentModel(id="haiku", name="Haiku")])

    ok_agents = _FakeAgents([info], reply=json.dumps({"title": "Update a", "body": ""}))
    draft = await WorkTexts(agents=ok_agents, nets=Nets()).draft(_session(repo), "commit")  # type: ignore[arg-type]
    assert draft.source == "agent"
    assert ok_agents.calls[0]["cwd_exists_at_close"] is True
    assert not Path(ok_agents.calls[0]["cwd"]).exists()

    fail_agents = _FakeAgents([info], reply=RuntimeError("agent error"))
    fallback = await WorkTexts(agents=fail_agents, nets=Nets()).draft(_session(repo), "commit")  # type: ignore[arg-type]
    assert fallback.source == "git"
    assert fail_agents.calls[0]["cwd_exists_at_close"] is True
    assert not Path(fail_agents.calls[0]["cwd"]).exists()


async def test_side_question_is_private_and_does_not_interrupt(tmp_path: Path) -> None:
    secret = "testsidekey0987654321"
    (tmp_path / ".env").write_text(f"API_TOKEN={secret}\n")
    db = Database(tmp_path / "side.db")
    await db.init()
    session = await db.create_session(title="Test", workspace_path=str(tmp_path), agent_id="local", model_id="default")
    await db.add_message(ChatMessage(id="prior", session_id=session.id, role="assistant",
                                     content=f"Use a blue button {secret}", created_at=session.created_at))
    before = await db.list_messages(session.id)
    lm = _FakeLM(["loaded"], f"Blue {secret}")
    writer = WorkTexts(db, lm, None, Nets())
    answer = await writer.side(session, f"What color? {secret}", None)
    assert "Blue" in answer and secret not in answer
    prompt = str(lm.prompts)
    assert "blue button" in prompt and "What color?" in prompt and secret not in prompt
    assert before == await db.list_messages(session.id)
    assert (await db.get_session(session.id)).title == "Test"
    unavailable = session.model_copy(update={"model_id": "not-loaded"})
    with pytest.raises(GitProblem):
        await writer.side(unavailable, "Keep this on the chosen model", None)
    assert len(lm.prompts) == 1


async def test_side_question_never_switches_accounts(tmp_path: Path) -> None:
    agents = _FakeAgents([AgentInfo(id="claude", name="Claude Code", state="ready")], "ok")
    from types import SimpleNamespace
    runner = SimpleNamespace(agents=agents)
    writer = WorkTexts(None, None, agents, Nets())
    with pytest.raises(GitProblem):
        await writer.side(_session(tmp_path), "Which file?", runner)
    assert not agents.calls
    session = _session(tmp_path, agent_id="claude")
    assert await writer.side(session, "Which file?", runner) == "ok"
    call = agents.calls[0]
    assert call["session_id"] != session.id
    assert not call["may_run"]
    assert call["ref"] is None and call["sandbox_policy"] == "read_only"
    assert call["cwd"] != str(tmp_path) and not Path(call["cwd"]).exists()


async def test_side_uses_and_releases_a_private_turn(tmp_path: Path) -> None:
    session = _session(tmp_path, agent_id="local").model_copy(update={"model_id": "blue"})
    lm = _FakeLM(["red", "blue"], "Done")
    writer = WorkTexts(None, lm, None, Nets())
    assert await writer.side(session, "Why?", None) == "Done"
    assert lm.turns[0] and lm.turns[0] != session.id
    assert lm.forgotten == lm.turns


async def test_side_includes_focus_and_steering(tmp_path: Path) -> None:
    db = Database(tmp_path / "side.db")
    await db.init()
    session = await db.create_session(title="Test", workspace_path=str(tmp_path), agent_id="local", model_id="blue")
    await db.add_message(ChatMessage(id="nudge", session_id=session.id, role="steer",
                                     content="Only Monday", created_at=session.created_at))
    lm = _FakeLM(["blue"], "Done")
    writer = WorkTexts(db, lm, None, Nets())
    session = session.model_copy(update={"current_focus": "Paris"})
    await writer.side(session, "Where and when?", None)
    assert "Only Monday" in str(lm.prompts) and "Paris" in str(lm.prompts)


async def test_retitle_without_loaded_model_scrubs_recent_text(tmp_path: Path) -> None:
    secret = "private_value_from_local_file"
    (tmp_path / ".env").write_text(f"APP_TOKEN={secret}\n")
    db = Database(tmp_path / "title.db")
    await db.init()
    session = await db.create_session(title="Test", workspace_path=str(tmp_path), agent_id="local", model_id="default")
    await db.add_message(ChatMessage(id="recent", session_id=session.id, role="user",
                                     content=f"Plan the harvest {secret}", created_at=session.created_at))
    writer = WorkTexts(db, _FakeLM([], "Unused"), None, Nets())
    title = await writer.side(session, "Title", None, retitle=True)
    assert "harvest" in title and secret not in title
