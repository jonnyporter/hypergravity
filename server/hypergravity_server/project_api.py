"""Git drafts, line history and the project's host."""

from __future__ import annotations

from collections.abc import Callable, Coroutine
import asyncio
import base64
import os
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi import Path as PathParam
from pydantic import BaseModel, Field

from . import project_icons, words
from .clone_project import ClonePlan, CloneRequest, Clones
from .files.pages import Place
from .git_api import Session
from .git_run import GitProblem
from .hosts.base import (
    HostAuthError, HostNotFound, Issue, IssuePage, IssueState, PublishedRepo, PullRequestPage, RequestAction, RequestView,
)
from .local_api import require_this_mac
from .models import SessionSummary, title_for
from .rights import allow, caller_rights, has_rights
from .work_api import ProjectFolder, _checked_project
from .work_requests import SessionRequestDetail
from .work_texts import Draft, DraftRequest, WorkTexts
from .work_why import NOTE_MISSING, WhyLine


class IconChange(BaseModel, extra="forbid"):
    image: str | None = Field(default=None, max_length=350000)
    source: Literal["automatic", "saved"] | None = None


class Snippet(BaseModel, extra="forbid"):
    name: str = Field(min_length=1, max_length=64, pattern=r"^[\w.-]+$")
    text: str = Field(min_length=1, max_length=20000)
    remove: bool = False


class SideQuestion(BaseModel, extra="forbid"):
    question: str = Field(min_length=1, max_length=20000)
    retitle: bool = False


class ProjectBody(BaseModel, extra="forbid"):
    path: str = Field(min_length=1, max_length=4096)


class OpenRequest(ProjectBody):
    number: int = Field(gt=0)
    own_copy: bool = True


class ActionBody(BaseModel, extra="forbid"):
    head_sha: str | None = None
    thread_id: str | None = None
    body: str | None = None
    enabled: bool | None = None
    reviewers: list[str] | None = None
    base: str | None = None


class IssueBody(ProjectBody):
    tracker: str | None = None


class LinkPR(IssueBody):
    pr_url: str


class NewIssue(IssueBody):
    title: str = Field(min_length=1)
    body: str = ""
    labels: list[str] = Field(default_factory=list)


class IssueChange(IssueBody):
    state: Literal["open", "closed"] | None = None
    labels: list[str] | None = None


class Publish(ProjectBody):
    name: str = Field(min_length=1)
    visibility: Literal["private", "public"]
    host_account: str | None = None


async def _ask[T](call: Coroutine[Any, Any, T]) -> T:
    try:
        return await call
    except HostAuthError as exc:
        raise HTTPException(401, str(exc)) from exc
    except HostNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except GitProblem as exc:
        raise HTTPException(409, str(exc)) from exc


def _detail(detail: SessionRequestDetail) -> dict[str, Any]:
    # The short request on a session omits the host's title, body and author.
    result = detail.model_dump()
    for key in ("title", "body", "is_draft", "base", "head_sha", "author", "host", "unresolved_comments"):
        result["request"][key] = result[key]
    return result


def register_project_routes(app: FastAPI, require_auth: Callable[..., Any]) -> None:
    look = [Depends(require_auth), allow("look")]
    change = [Depends(require_auth), allow("all")]
    here = [Depends(require_auth), Depends(require_this_mac), allow("mac_only")]

    async def known_folder(path: str) -> None:
        if not any(app.state.work.project_of(s) == path for s in await app.state.db.list_sessions()):
            raise HTTPException(404, words.NO_KNOWN_PROJECT)

    @app.get("/api/project/icon", dependencies=look)
    async def get_icon(path: ProjectFolder, known: str | None = Query(None, max_length=64)) -> dict[str, str | bool]:
        await known_folder(path)
        db = app.state.db
        icon = await db.project_icon(path)
        if icon.source == "automatic":
            current = await asyncio.to_thread(project_icons.discover, path)
            if current and current != icon.picture:
                await db.remember_icon(path, current)
                icon = await db.project_icon(path)
        return icon.response(known)

    @app.post("/api/project/icon", dependencies=change)
    async def choose_icon(path: ProjectFolder, body: IconChange) -> dict[str, str]:
        await known_folder(path)
        db = app.state.db
        if (body.source is None) == (body.image is None):
            raise HTTPException(422, words.DOC_UNREADABLE)
        if body.source == "automatic":
            picture = await asyncio.to_thread(project_icons.discover, path)
        elif body.source == "saved":
            picture = (await db.project_icon(path)).original
            if not picture:
                raise HTTPException(422, words.DOC_UNREADABLE)
        else:
            try:
                picture = project_icons.picture(base64.b64decode(body.image or "", validate=True))
            except ValueError:
                picture = ""
            if body.image and not picture:
                raise HTTPException(422, words.DOC_UNREADABLE)
        source = "automatic" if body.source == "automatic" else "custom" if picture else "hidden"
        await db.save_icon(path, project_icons.Icon(picture, source))
        return {"image": picture}

    @app.get("/api/snippets", dependencies=change)
    async def snippets() -> dict[str, str]:
        return await app.state.db.snippets()

    @app.post("/api/snippets", dependencies=change)
    async def save_snippet(body: Snippet) -> dict[str, str]:
        if not body.text.strip() or body.text.lstrip().startswith("/") or not await app.state.db.change_snippet(
            body.name, body.text, body.remove
        ):
            raise HTTPException(409, words.SNIPPET_REFUSED)
        return await snippets()

    clones = Clones()

    @app.post("/api/project/clone", dependencies=change)
    async def clone(body: CloneRequest) -> ClonePlan | None:
        return await clones.handle(body)

    @app.post("/api/sessions/{session_id}/side", dependencies=change)
    async def side(session: Session, body: SideQuestion) -> dict[str, str]:
        state = app.state
        writer = WorkTexts(state.db, state.lmstudio, state.agent.agents, state.agent.nets)
        question = body.question
        if body.retitle:
            question = ("Suggest one short title for what this conversation became, prioritizing recent decisions "
                        "and results. Use the language of the messages. Return only the title on one line.")
        answer = await _ask(writer.side(session, question, state.agent, retitle=body.retitle))
        if body.retitle:
            answer = title_for(answer.strip(' "#*\n'))
            if not answer:
                raise HTTPException(409, words.NOT_OFFERED)
        return {"answer": answer}

    @app.post("/api/sessions/{session_id}/git/draft", dependencies=look)
    async def draft(session: Session, body: DraftRequest, request: Request) -> Draft:
        state = app.state
        writer = WorkTexts(state.db, state.lmstudio, state.agent.agents, state.agent.nets, state.projects)
        return await _ask(writer.draft(session, body.kind, git_only=not has_rights(caller_rights(request), "all")))

    @app.get("/api/sessions/{session_id}/request", dependencies=look)
    async def request_detail(session: Session) -> dict[str, Any]:
        return _detail(await _ask(app.state.work.requests.detail(session.id)))

    @app.post("/api/sessions/{session_id}/request/{action}", dependencies=change)
    async def act(session: Session, action: RequestAction, body: ActionBody, request: Request) -> dict[str, Any]:
        reviewed = getattr(request.state, "reviewed_tests", {}).get(session.id)
        return _detail(await _ask(app.state.work.requests.act(
            session.id, action, reviewed=reviewed, **body.model_dump()
        )))

    @app.get("/api/project/requests", dependencies=look)
    async def requests(path: ProjectFolder, view: RequestView = "open", page: int = Query(1, ge=1)) -> PullRequestPage:
        return await _ask(app.state.work.requests.list_requests(path, view=view, page=page))

    @app.post("/api/requests/open", dependencies=change)
    async def open_request(body: OpenRequest, request: Request) -> dict[str, SessionSummary]:
        path = await _checked_project(body.path, request)
        session, _ = await _ask(app.state.work.requests.open_request(path, body.number, own_copy=body.own_copy))
        return {"session": session}

    @app.get("/api/project/issues", dependencies=look)
    async def issues(
        path: ProjectFolder, tracker: str | None = None, q: str = "", state: IssueState = "open", page: int = Query(1, ge=1)
    ) -> IssuePage:
        return await _ask(app.state.work.requests.list_issues(path, tracker=tracker, query=q, state=state, page=page))

    @app.post("/api/project/issues", dependencies=change)
    async def create_issue(body: NewIssue, request: Request) -> Issue:
        path = await _checked_project(body.path, request)
        return await _ask(app.state.work.requests.create_issue(path, body.title, body.body, labels=body.labels, tracker=body.tracker))

    @app.patch("/api/project/issues/{number}", dependencies=change)
    async def update_issue(number: str, body: IssueChange, request: Request) -> Issue:
        path = await _checked_project(body.path, request)
        return await _ask(app.state.work.requests.update_issue(path, number, state=body.state, labels=body.labels, tracker=body.tracker))

    @app.post("/api/project/issues/{number}/link-pr", dependencies=change)
    async def link_pr(number: str, body: LinkPR, request: Request) -> dict[str, Any]:
        path = await _checked_project(body.path, request)
        return await _ask(app.state.work.requests.link_pr(path, number, body.pr_url, body.tracker))

    @app.post("/api/project/publish", dependencies=here)
    async def publish(body: Publish, request: Request) -> PublishedRepo:
        path = await _checked_project(body.path, request)
        return await _ask(app.state.work.requests.publish_repo(
            path, body.name, visibility=body.visibility, host_account=body.host_account,
        ))

    @app.get("/api/project/why-line", dependencies=look)
    async def why_line(
        path: ProjectFolder, file: str, line: Annotated[int, Query(gt=0)], session_id: str | None = None,
    ) -> WhyLine:
        place = Place(path)
        if session_id is not None:
            session = await app.state.db.get_session(session_id)
            if session is None:
                raise HTTPException(404, "Session not found")
            if os.path.realpath(app.state.work.project_of(session)) != os.path.realpath(path):
                raise HTTPException(403, words.NO_KNOWN_PROJECT)
            place = Place(session.workspace_path, session)
        opened = await app.state.files.open(place, file, as_text=True)
        if opened["text"] is None:
            return WhyLine(file=file, line=line, note=NOTE_MISSING)
        return await app.state.why.why(place.folder, opened["path"], line, opened["text"], project=path)
