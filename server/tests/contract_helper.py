"""Real app for PhoneTests with local substitutes for programs and no external services."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import subprocess
import sys
import zipfile
from functools import partial
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock
from urllib.parse import parse_qs

import httpx
import uvicorn
from pydantic import TypeAdapter, ValidationError
from starlette.datastructures import State
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from hypergravity_server import agents_api, config, git_work, local_api, tools_api, work_requests
from hypergravity_server.agents import remote_api, setup
from hypergravity_server.db import utc_now
from hypergravity_server.files.branch import branch_of
from hypergravity_server.hosts.base import (
    CheckItem, Host, Issue, IssuePage, PublishedRepo, PullRequestDetail, PullRequestPage, PullRequestSummary,
    ReviewThread,
)
from hypergravity_server.lifecycle import open_listening_sockets
from hypergravity_server.main import create_app
from hypergravity_server.lmstudio import LMStudioClient, StreamEvent
from hypergravity_server.localmodels import routes
from hypergravity_server.mcp_oauth import OAuthSignInState
from hypergravity_server.models import ApprovalRequest
from tests.test_agents import put_stand_in
from tests.test_server import MockLMStudioClient
from tests.test_terminal_perms import _pair


def prepare(project: Path) -> None:
    home = project.parent
    resolved_home = home.resolve()
    assert Path.home().resolve() == resolved_home and resolved_home.name.startswith("hg-phone-")
    for program in ("claude", "codex", "agy", "open"):
        put_stand_in(home / "programs" / program)
    if "accounts" in sys.argv:
        (home / "programs/signed-out-codex").touch()

        async def waiting(program: str, env: dict[str, str], on: setup.Where, show: setup.Show) -> None:
            show("Waiting", "https://example.test/login")
            await asyncio.Event().wait()

        setup.WAYS["codex"] = setup.Way("OpenAI", ("mac", "phone"), waiting)

    def endpoint(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "example.test"
        assert request.headers["Authorization"] == "Bearer sample"
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "pear"}]})
        assert json.loads(request.content)["model"] == "apple"
        return httpx.Response(200, json={"choices": [{
            "message": {"role": "assistant", "content": "Four pears"}, "finish_reason": "stop",
        }]})

    transport = httpx.MockTransport(endpoint)
    agents_api.httpx = Mock(wraps=httpx)
    agents_api.httpx.AsyncClient = lambda **kwargs: httpx.AsyncClient(transport=transport, **kwargs)
    remote_api.httpx = agents_api.httpx

    async def reveal(command: str, flag: str, path: str) -> AsyncMock:
        assert (command, flag) == ("/usr/bin/open", "-R")
        assert Path(path).resolve().is_relative_to(resolved_home)
        return AsyncMock()

    for module in [tools_api, routes]:
        module.asyncio = Mock(wraps=asyncio)
        module.asyncio.create_subprocess_exec = reveal
    os.environ["HYPERGRAVITY_KEEP_KEY"] = secrets.token_hex(32)
    os.environ["GIT_CONFIG_GLOBAL"] = str(home / "gitconfig")
    os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
    (home / "gitconfig").write_text("[user]\nname = Test\nemail = test@localhost\n[init]\ndefaultBranch = main\n")
    (project / "notes.txt").write_text("Read me\n")
    (project / "numbers.csv").write_text("fruit,count\npear,17\n")
    (project / ".gitignore").write_text(".env\n")
    (project / ".env.example").write_text("# Fruit colour\nTEST_COLOUR=red\n")
    with zipfile.ZipFile(project / "book.zip", "w") as book:
        book.writestr("part/one.txt", "The first chapter.\n")
        book.writestr(".env", "SECRET_KEY=supersecret123456\n")
    for command in (["init", "-q"], ["add", "."], ["commit", "-qm", "First"]):
        subprocess.run(["git", *command], cwd=project, check=True)
    if "gitCopy" in sys.argv:
        os.environ["GIT_ALLOW_PROTOCOL"] = "file"
        remote = str(home / "upstream.git")
        subprocess.run(["git", "clone", "-q", "--bare", ".", remote], cwd=project, check=True)
        subprocess.run(["git", "remote", "add", "origin", remote], cwd=project, check=True)
        git_work.open_pull_request = AsyncMock(return_value=git_work.PullRequest(
            url="https://example.test/3", number=3, state="OPEN", title="Harvest",
        ))
    tip = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=project, text=True).strip()
    host = AsyncMock(spec=Host)
    host.kind, host.name = "github", "GitHub"
    summary = PullRequestSummary(number=3, title="Harvest", url="https://example.org/pull/3", head_sha=tip)
    host.list_requests.return_value = PullRequestPage(requests=[summary], host="github")
    host.view_request.return_value = PullRequestDetail(
        **summary.model_dump(), body="Collect pears", host="github", reviewers=["Tim"],
        checks=[CheckItem(name="unit", workflow="Tests", state="passed")],
        threads=[ReviewThread(id="5", path="notes.txt", line=1, body="More pears", author="Sam", outdated=True)],
    )
    issue = Issue(number=4, title="Count", body_excerpt="How many", labels=["new"])
    host.list_issues.return_value = IssuePage(issues=[issue], host="github")
    host.create_issue.return_value = issue
    host.update_issue.return_value = issue.model_copy(update={"state": "closed"})
    host.publish_repo.return_value = PublishedRepo(
        name="orchard", visibility="private", host="github", url="https://example.org/orchard",
    )
    work_requests.host_for_folder = AsyncMock(return_value=host)


def ignored(scope: Scope, body: bytes) -> set[str]:
    route = scope["route"]
    known = set()
    pending = [route.dependant]
    while pending:
        dependency = pending.pop()
        pending.extend(dependency.dependencies)
        known.update(field.alias for field in dependency.query_params)
    extra = set(parse_qs(scope["query_string"].decode(), keep_blank_values=True)) - known
    if body:
        # Tools parses credentials privately to keep validation errors out of the response.
        private = {
            "/api/tools/web/secret": tools_api.WebSecretRequest,
            "/api/tools/servers/{id}/secret": tools_api.ServerSecretRequest,
        }
        model = route.body_field.field_info.annotation if route.body_field else private.get(route.path)
        if model is None:
            if json.loads(body) not in ({}, None):
                extra.add("unexpected body")
            return extra
        try:
            TypeAdapter(model).validate_json(body, extra="forbid")
        except ValidationError as error:
            extra.update(".".join(map(str, e["loc"])) for e in error.errors() if e["type"] == "extra_forbidden")
    return extra


def stand_in_program(state: State, project: Path) -> None:
    engine = state.work.projects._engine
    ask = engine.ask
    started = "2026-01-15T13:45:00Z"

    async def answer(what: str, **fields: Any) -> dict[str, Any]:
        if what == "running":
            return {"programs": [{
                "name": "Garden", "pid": 321, "started_at": started, "seconds": 13, "command": "garden",
                "folder": str(project), "ports": [], "cpu": 2.1, "memory": 1024, "is_agent": False,
                "is_left_over": True, "runs_away": False,
            }] if str(project) in fields["paths"] else []}
        if what == "stop":
            assert fields["pid"] == 321 and fields["started_at"] == started and not fields["force"]
            return {"name": "Garden", "has_ended": True, "ports": []}
        return await ask(what, **fields)

    engine.ask = answer


async def losses(state: State, project: Path) -> asyncio.Task[str]:
    session = await state.db.create_session(title="Garden", workspace_path=str(project), model_id="default")
    env = project / ".env"
    env.write_text("COLOUR=green\nTREES=4\n")
    await state.losses.before(session.id, "run", str(project))
    env.write_text("TREES=4\n")
    await state.losses.after(session.id, "run", "Codex")
    branch = branch_of(str(project / ".git")).first
    for file in ["notes.txt", "more.txt"]:
        path = project / file
        path.write_text("Read me\n")
        state.files._by_hand.typed(str(path), "Read me\n", "Read me\nPears\n", branch)
    await state.files._look_at_typed(str(project), "Codex", {session.id})
    return asyncio.create_task(state.asked.ask(session.id, "FRUIT_KEY", "Check the harvest", "Codex"))


async def serve(port: int, lm: LMStudioClient) -> None:
    project = Path.cwd() / "project"
    prepare(project)
    release = Path(__file__).resolve().parents[2] / "engine/.build/release/hypergravity-engine"
    if release.is_file():
        os.environ["HYPERGRAVITY_ENGINE"] = str(release)
    else:
        os.environ.pop("HYPERGRAVITY_ENGINE", None)
    config._discover_lan_ip = lambda: "127.0.0.1"
    config._discover_tailscale_ip = lambda: None
    local_api.start_local_server = lambda url: "running"
    cfg = config.load_or_create_config()
    cfg.port = port
    cfg.default_workspace = str(project)
    # The phone speaks the paired protocol on IPv6 loopback. Only the Mac uses HTTP.
    host = "0:0:0:0:0:0:0:1" if "paired" in sys.argv else "127.0.0.1"
    local, network = open_listening_sockets(host, port)
    app = create_app(config=cfg, lmstudio=lm, network=network, enable_mdns=False, enable_wormhole=False)

    questions: list[asyncio.Future[Any]] = []

    async def record(inner: ASGIApp, scope: Scope, receive: Receive, send: Send) -> None:
        body = bytearray()
        if "external" in sys.argv and scope.get("path") == "/api/pending" and not questions:
            copy, = await app.state.db.list_sessions()
            action = app.state.work.external_mcp._bring_in({"path": copy.workspace_path, "message": "Count pears"})
            questions.append(asyncio.create_task(action))

        async def read() -> Message:
            message = await receive()
            if message["type"] == "http.request":
                body.extend(message.get("body", b""))
            return message

        async def observe(message: Message) -> None:
            if message["type"] == "lifespan.startup.complete":
                stand_in_program(app.state, project)
                _, visit = _pair(app.state.devices)
                visit.end()
                service = app.state.tools
                service._http_transport = httpx.MockTransport(lambda _: httpx.Response(401))
                service._ip_resolver = AsyncMock(return_value=["93.184.216.34"])
                service._oauth.start = AsyncMock(return_value=OAuthSignInState("waiting", line="Sign in"))
                service._oauth.wait = AsyncMock(return_value=None)
                if "losses" in sys.argv:
                    questions.append(await losses(app.state, project))
                if "paired" in sys.argv:
                    await app.state.db.create_external_mcp_request(
                        request_id="choose-fruit", project_path=str(project), session_id=None,
                        kind="ask_person", prompt="Which fruit?", options=["Pears", "Apples"],
                    )
                if "batch" in sys.argv:
                    for title in ("Pear", "Plum", "Peach"):
                        session = await app.state.db.create_session(
                            title=title, workspace_path=str(project), model_id="default"
                        )
                        approval = ApprovalRequest(
                            id=title.lower(), session_id=session.id, tool_call_id=title, tool_name="run_command",
                            command="echo fruit", summary="Print the name", sandboxed=True, created_at=utc_now(),
                            arguments_json=json.dumps({"command": "echo fruit"}),
                        )
                        questions.append(await app.state.agent.wait_for_approval(approval, run_id=title))
                        await app.state.db.create_approval(approval)
                        await app.state.work._note_approval(session.id, approval)
                    await app.state.db.create_external_mcp_request(
                        request_id="bring-peach", project_path=str(project), session_id=session.id,
                        kind="bring_in", prompt="Bring in the peach work?", message="Add peaches",
                    )
            if message["type"] == "http.response.start" and "route" in scope:
                with Path("calls").open("a") as log:
                    print(message["status"], scope["method"], scope["route"].path, file=log)
                if message["status"] < 300:
                    for field in ignored(scope, body):
                        with Path("ignored").open("a") as log:
                            print(scope["method"], scope["route"].path, field, file=log)
            if message["type"] == "websocket.send" and "text" in message and scope["path"].startswith(
                ("/ws/files", "/ws/events", "/ws/sessions/")
            ):
                event = json.loads(message["text"])
                with Path("events").open("a") as log:
                    print(scope["route"].path, event.get("type"), *sorted(event), file=log)
            await send(message)

        await inner(scope, read, observe)

    # Record the inner HTTP requests made by paired phones as well as direct requests.
    app.add_middleware(lambda app: partial(record, app))
    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=port, log_level="warning", timeout_graceful_shutdown=3,
    ))
    await server.serve(sockets=[local])
    for question in questions:
        question.cancel()
    await asyncio.gather(*questions, return_exceptions=True)


async def main(port: int) -> None:
    if "library" not in sys.argv:
        from hypergravity_server.localmodels.process import reading

        lm = MockLMStudioClient(scripted_turns=[[
            reading(10, 20, 50, 0.5),
            StreamEvent(kind="content_delta", text="An answer"),
            StreamEvent(kind="tool_draft", tool_name="write_file",
                        text='{"path":"notes.txt","content":"Green"}'),
            StreamEvent(kind="tool_calls"),
            StreamEvent(kind="speed", figures={
                "kept": 10, "read": 40, "read_seconds": 2.5, "written": 9, "write_seconds": 1.2, "guessed": 3,
            }),
            StreamEvent(kind="done", finish_reason="stop"),
        ]])
        lm.base_url = "http://127.0.0.1:9"
        await serve(port, lm)
        return

    from hypergravity_server.localmodels import fit, getting, helpers
    from hypergravity_server.localmodels.library import Library
    from hypergravity_server.localmodels.service import Installed, LocalModels
    from tests.support.fake_hub import Site
    from tests.test_local_models import make_gguf

    home = Path.cwd()
    fit.graphics_limit = lambda: 24 * 10**9
    fit.is_plugged_in = lambda: False
    getting.move_to_trash = lambda path: bool(path.rename(home / "Trash" / path.name))
    library = Library(home / "settings", home=home, env={}, use_spotlight=False)
    local = LocalModels(library, Installed(), base_url="http://127.0.0.1:9")
    async with Site() as hub:
        local.getting.hub.site = hub.address
        # The paused response must contain at least one complete 1 MiB download chunk.
        data = make_gguf(home / "made/small.gguf", "qwen3").read_bytes() + bytes(3_000_000)
        hub.add("maker/small", {"small-Q4_K_M.gguf": data})
        name = "One-DFlash2-Q4_K_M"
        extra = make_gguf(home / f"made/{name}.gguf", "dflash", chats="").read_bytes()
        known = helpers.Known("One", "gguf", "help/One-GGUF", "0" * 40, name, len(extra), 7, {"per_token": 100})
        helpers._known = lambda: (known,)
        make_gguf(home / "project/one.gguf", "qwen3")
        hub.add(known.repo, {f"{name}.gguf": extra})
        hub.faults = ["wait"]
        try:
            await serve(port, local)
        finally:
            hub.go_on.set()


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1])))
