"""Publish only the heads the person selected. A sibling failure never undoes a push."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field, StrictBool

from . import git_work, words
from .files.hiding import without_secrets
from .git_run import GitProblem, run
from .models import SessionSummary, WorkRequest
from .work import RepoRecord
from .work_multi_lander import Journal, writable

if TYPE_CHECKING:
    from .work_keeper import WorkKeeper


class PushItem(BaseModel, extra="forbid"):
    repo_id: str
    expected_tip: str = Field(max_length=64)


class RequestItem(PushItem):
    title: str = Field(min_length=1, max_length=500)
    body: str = Field(default="", max_length=60000)
    draft: StrictBool = False


class PushAll(BaseModel, extra="forbid"):
    repos: list[PushItem] = Field(min_length=1, max_length=200)


class OpenAll(BaseModel, extra="forbid"):
    items: list[RequestItem] = Field(min_length=1, max_length=200)


async def _gh(folder: str, *command: str, body: str | None = None) -> str:
    status, result, _ = await run(["gh", "pr", *command], folder, given=body, limit=60)
    if status:
        raise GitProblem(words.NOT_OFFERED)
    return result


class WorkMultiRequests:
    def __init__(self, keeper: WorkKeeper) -> None:
        self.keeper = keeper

    async def send(self, session: SessionSummary, request: PushAll | OpenAll) -> dict[str, Any]:
        sid = session.id
        multi = self.keeper.multi
        record = multi.record(sid)
        opening = isinstance(request, OpenAll)
        items = request.items if isinstance(request, OpenAll) else request.repos
        wanted = {item.repo_id: item for item in items}
        repos = writable(record)
        if len(wanted) != len(items) or wanted.keys() - {r.id for r in record.repos}:
            raise GitProblem(words.NOT_OFFERED)
        async with multi.locked(repos):
            if multi.record(sid) is not record:
                raise GitProblem(words.NOT_OFFERED)
            folders = [record.project, *(path for r in record.repos for path in (r.folder, r.path))]
            clean = await self.keeper.requests._project_scrubber(sid, *folders)
            if clean is None:
                raise GitProblem(words.NOT_OFFERED)

            def safe(value: str) -> str:
                if clean is None or without_secrets(clean(value)) != value:
                    raise GitProblem(words.MULTI_PRIVATE)
                return value

            j = multi.latest.get(sid)
            if j:
                j = j.model_copy(deep=True)
            selected: list[tuple[RepoRecord, str, PushItem, str]] = []
            for r in repos:
                if r.id not in wanted:
                    continue
                item = wanted[r.id]
                landed = j and j.prepared_merges.get(r.id) and r.id in j.applied_repos
                if landed and not opening and j and j.prepared_merges[r.id] != item.expected_tip:
                    raise GitProblem(words.BATCH_FILES_CHANGED)
                branch = r.target if landed and not opening else await git_work.current_branch(r.folder)
                if not branch:
                    raise GitProblem(words.NOT_OFFERED)
                remote = await git_work._remote_of(r.folder, branch)
                if not remote:
                    continue
                url = await git_work.push_destination(r.folder, remote, github=opening)
                if not url or (r.remote and url != r.remote):
                    raise GitProblem(words.NOT_OFFERED)
                if not item.expected_tip or await git_work.tip_of(r.folder, f"refs/heads/{branch}") != item.expected_tip:
                    raise GitProblem(words.BATCH_FILES_CHANGED)
                if isinstance(item, RequestItem):
                    if (not re.fullmatch(r"github\.com/[\w.-]+/[\w.-]+", url) or branch == r.target
                            or not item.title.strip() or not r.target):
                        raise GitProblem(words.NOT_OFFERED)
                    git_work.refuse_secrets_in_text(safe(item.title), where="title")
                    git_work.refuse_secrets_in_text(safe(item.body), where="body")
                base = await git_work._push_base(r.folder, branch, remote)
                await git_work.refuse_keys_in(r.folder, base, item.expected_tip)
                selected.append((r, branch, item, safe(url)))

            pushed, opened, failed = {}, {}, {}
            if selected:
                if not j:
                    j = Journal(session_id=sid, project=self.keeper.project_of(session), repos=[], phase="aborted")
                previous = j.phase
                for r, branch, item, url in selected:
                    try:
                        opts = await self.keeper.git_options(sid, r.folder, git_work.PUSH_HOOKS)
                        j.push_results[r.id] = "unknown"
                        await multi.save(j, "pushing")
                        pushed[r.id] = safe(await git_work.push(
                            r.folder, branch, expected_tip=item.expected_tip, expected_remote=url, github=opening, **opts
                        ))
                        r.push_state, r.push_error = "pushed", None
                        j.push_results[r.id] = "pushed"
                        await multi.save(j, "pushing")
                        if isinstance(item, RequestItem):
                            clean = await self.keeper.requests._project_scrubber(sid, *folders)
                            if clean is None:
                                raise GitProblem(words.MULTI_PRIVATE)
                            safe(item.title)
                            safe(item.body)
                            pr = await self._open(r, branch, item, safe(url))
                            r.request = WorkRequest(number=pr.number, url=safe(pr.url), waits_for="draft" if item.draft else None)
                            opened[r.id] = pr
                    except (GitProblem, OSError, TimeoutError, ValueError):
                        failed[r.id] = words.MULTI_REQUEST_FAILED if r.id in pushed else words.MULTI_PUSH_FAILED
                        if r.id not in pushed:
                            r.push_state, r.push_error = "refused", failed[r.id]
                    await self.keeper.save(sid)
                for r, _, item, url in selected:
                    if r.id not in opened or len(opened) < 2 or not isinstance(item, RequestItem):
                        continue
                    try:
                        pr = opened[r.id]
                        host = ["--repo", url]
                        current = json.loads(await _gh(
                            r.folder, "view", str(pr.number), "--json", "body,headRefOid", *host
                        ))
                        if not isinstance(current, dict) or not isinstance(current.get("body"), str):
                            raise GitProblem(words.NOT_OFFERED)
                        block = "\n".join(f"#{other.number} {other.url}" for key, other in opened.items() if r.id != key)
                        if block in current["body"]:
                            continue
                        if current["body"].strip() != item.body.strip() or current["headRefOid"] != item.expected_tip:
                            raise GitProblem(words.NOT_OFFERED)
                        clean = await self.keeper.requests._project_scrubber(sid, *folders)
                        if clean is None:
                            raise GitProblem(words.MULTI_PRIVATE)
                        safe(url)
                        body = safe(f"{item.body.rstrip()}\n\n{words.RELATED_REQUESTS}\n{block}".lstrip())
                        git_work.refuse_secrets_in_text(body, where="body")
                        await _gh(r.folder, "edit", str(pr.number), "--body-file", "-", *host, body=body)
                    except (GitProblem, OSError, TimeoutError, ValueError, KeyError, TypeError):
                        failed[r.id] = words.MULTI_LINK_FAILED
                await multi.save(j, previous)
                self.keeper.tell(sid)
            return {"opened": opened, "failed": failed} if opening else {"pushed": pushed, "refused": failed}

    async def _open(self, r: RepoRecord, branch: str, item: RequestItem, url: str) -> git_work.PullRequest:
        if r.request and r.request.state == "open":
            link = r.request.url
        else:
            cmd = ["create", "--head", branch, "--base", str(r.target), "--title", item.title, "--body-file", "-"]
            if item.draft:
                cmd.append("--draft")
            link = (await _gh(r.folder, *cmd, "--repo", url, body=item.body)).strip()
        if not (match := re.fullmatch(rf"https://{re.escape(url)}/pull/([0-9]+)", link)):
            raise GitProblem(words.NOT_OFFERED)
        return git_work.PullRequest(number=int(match[1]), url=link, state="OPEN", title=item.title)
