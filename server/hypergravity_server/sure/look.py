"""The public facts and the private facts that must still match at the point of use."""

from __future__ import annotations

import asyncio
import hashlib
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request

from .. import branches, git_run, git_work, no_project, words
from ..computer import words as computer_words
from ..config import get_hostname
from ..last_change import last_change
from ..models import NEW_SESSION_TITLE, CreateSessionRequest, UpdateSessionRequest
from ..files.api import place_for
from ..files.spots import Refused, find
from ..lifecycle import CommandRegistry
from ..work import GuardFinding, active_guard_findings, test_differences, test_notice
from ..words import clean_said

TEST_ACTIONS = {"merge", "merge_all", "pull", "pulls", "merge_pr", "squash", "auto_merge", "commit", "commit_push", "push"}
GIT = {"incoming", "commit", "merge", "merge_all", "push", "commit_push", "copy", "restore", "discard", "pull", "pulls",
       "undo_merge", "publish", "move", "merge_pr", "squash", "close_pr", "ready", "base", "auto_merge"}
OUTSIDE = {"push", "commit_push", "pull", "pulls", "publish", "move", "merge_pr", "squash", "close_pr",
           "reopen_pr", "ready", "auto_merge", "reviewers", "base", "link_pr", "issue"}
LOSS = {"stop_left", "states", "lines", "discard", "space", "comment", "rule", "night_task", "delete_session", "keys", "index", "widget"}


@dataclass
class View:
    kind: str
    subject: str = ""
    step: bool = False
    tests: list[GuardFinding] = field(default_factory=list)
    reviewed: dict[str, list[str]] = field(default_factory=dict)
    group_tests: list[str] | None = None
    group_merge: bool = False
    branch: str = ""
    facts: list[str] = field(default_factory=list)
    tasks: list[dict[str, Any]] = field(default_factory=list)
    afterwards: str | None = None
    destinations: list[str] = field(default_factory=list)
    checks: dict[str, Any] | None = None
    warning: str | None = None
    undo: str = field(default_factory=lambda: words.SURE_NO_UNDO)
    reversible: bool = False
    commits: int = 0
    # Only a digest of these values survives the request.
    seen: list[Any] = field(default_factory=list)
    targets: list[Any] = field(default_factory=list)
    leftovers: dict[int, str] = field(default_factory=dict)
    checkpoint_tree: str | None = None
    rewind: branches.Plan | None = None
    approved: dict[str, tuple[str | None, ...]] = field(default_factory=dict)
    push: dict[str, str | None] = field(default_factory=dict)

    def show(self, *, structured: bool = True) -> dict[str, Any]:
        verb = words.SURE_ACTIONS[self.kind]
        if self.kind == "push" and self.commits > 0:
            verb = words.sure_push(self.commits)
        title = words.sure_question(verb, self.subject)
        if self.kind == "screen" and self.subject:
            title = words.sure_screen(self.subject)
        if self.kind == "bypass" and self.subject:
            title = words.sure_bypass(self.subject)
        if self.kind in {"merge", "merge_all"} and self.branch:
            title = words.sure_merge(_short(self.branch))
        extra = {}
        warning = self.warning
        if self.tests:
            ordered = sorted(self.tests, key=lambda f: f.kind != "reversed")
            notice = test_notice(ordered) if structured else test_differences(ordered)
            warning = "\n".join(filter(None, [notice, warning]))
            extra["changed_tests"] = True
            if structured:
                extra["comparison"] = [f.model_dump() for f in ordered]
        return dict(**extra, required=True, title=title, action=verb, facts=list(dict.fromkeys(filter(None, self.facts))),
                    tasks=self.tasks, afterwards=self.afterwards,
                    checks=self.checks, warning=warning, undo=self.undo, reversible=self.reversible,
                    destructive=self.kind in LOSS and not self.reversible)


def _version(path: Path) -> tuple[Any, ...]:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return ("missing",)
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, last_change(path, info))


def _files(path: Path) -> str:
    """Use metadata, including children of a folder. Never open a key or follow a link."""
    result = hashlib.sha256()

    def add(item: Path) -> None:
        result.update(repr((item, _version(item))).encode())
        if not item.is_symlink() and item.is_dir():
            for child in sorted(item.iterdir()):
                add(child)
    add(path)
    return result.hexdigest()


async def _tree(root: str, view: View, target: str = "", *, sending: str | None = None) -> None:
    """Include local edits that arrived since the last work update, even without the Git engine."""
    if not os.path.isdir(root):
        view.seen.append(("missing", root))
        return
    status, lines, _ = await git_run.run(
        ["git", "status", "--porcelain=v1", "--branch", "--untracked-files=all", "--no-renames", "-z"], root
    )
    if status:
        if (Path(root) / ".git").exists():
            raise HTTPException(409, words.SURE_UNAVAILABLE)
        view.seen.append((root, _version(Path(root))))
        return
    branch = await git_work.current_branch(root)
    tip = await git_work.tip_of(root, "HEAD")
    target = target or view.branch or branch or ""
    destination = await git_work.tip_of(root, f"refs/heads/{target}") if target else None
    view.targets.append((root, target, destination))
    changes = [line[3:] for line in lines.split("\0")[1:] if line]
    versions = await asyncio.to_thread(lambda: [_version(Path(root) / path) for path in changes])
    common = await git_run.ask(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    config = _version(Path(common) / "config") if common else None
    view.seen.append((branch, tip, lines, versions, config))
    if changes and branch == target:
        view.warning = view.warning or words.SURE_DIRTY
    if view.kind in OUTSIDE and not view.push:
        send = view.branch if view.kind == "push" and view.branch else branch
        if sending is not None:
            send = sending
        remote = await git_work._remote_of(root, send)
        url = await git_work.push_destination(root, remote) if remote else None
        view.seen.append((send, remote, url))
        if sending is not None:
            view.facts.append(_short(send))
        elif view.kind in {"push", "commit_push"}:
            pushed = tip if send == branch else await git_work.tip_of(root, f"refs/heads/{send}")
            view.push = {"branch": send, "expected_tip": pushed or "", "expected_remote": url}
        if url:
            view.destinations.append(_short(url.split("?")[0]))
    if not view.branch and sending is None:
        view.branch = target if view.kind in {"merge", "merge_all", "undo_merge"} else branch or ""


def _short(value: Any) -> str:
    return clean_said(str(value or ""))[:160]


async def _session(request: Request, view: View, sid: str, proposal: dict[str, Any] | None = None) -> None:
    state = request.app.state
    session = await state.db.get_session(sid)
    if session is None:
        raise HTTPException(404, "Session not found")
    keeper = state.work
    project = keeper.project_of(session)
    record = keeper.record_of(sid)
    view.seen.append((sid, session.title, session.workspace_path, session.copy_of, session.message_count,
                      session.updated_at, session.agent_id, session.is_active))
    title = _short(keeper._scrub_text(sid, session.title))
    view.subject = view.subject or title
    view.facts.extend([title, _short(Path(project).name)])
    item = dict(id=sid, title=title, project=_short(Path(project).name))
    view.tasks.append(item)
    if view.kind == "restore_mode":
        sources = keeper.tainted_by(sid)
        view.seen.append((sources, keeper.allowed_origins(sid)))
        view.facts.extend([words.SURE_MODE, *map(_short, sources)])
    if view.kind not in GIT:
        if view.kind == "delete_session" and session.is_in_copy:
            view.facts.append(words.SURE_AFTER_COPY)
            await _tree(session.workspace_path, view)
        return
    multi = bool(record and len(record.repos) > 1)
    if multi:
        await keeper.refresh_repos(sid, record)
    elif record and (record.is_copy or record.touched):
        await keeper.look(sid, run_guard=view.kind in TEST_ACTIONS, update_read_first=False)
    if view.kind in TEST_ACTIONS and (found := active_guard_findings(record)):
        view.tests.extend(found)
        view.reviewed[sid] = [f.id for f in found]
        item["tests"] = view.reviewed[sid]
        view.seen.append((sid, found))
    work = keeper.work_for(session)
    facts = keeper.facts_of(sid)
    view.seen.append((work.checks, work.main, work.changes, work.clash, work.request, work.repos, work.landing_id))
    if view.kind == "undo_merge" and work.undo_tips and work.main:
        for branch, tip in work.undo_tips.items():
            view.facts.append(f"{_short(branch)}  {tip[:9]}")
        view.warning = words.sure_remove_merge(_short(work.main.branch))
    if work.request:
        view.facts.append(_short(work.request.url.split("?")[0]))
    if view.kind == "push" and view.step and work.main:
        view.branch = work.main.branch or ""
    if record:
        view.seen.append((record.target, record.excluded_parts, record.others))
    if facts:
        view.seen.append((facts.branch, facts.tip, facts.tree, facts.results, facts.remote))
        view.targets.append((facts.target, facts.target_tip))
        view.approved[sid] = (facts.tip, facts.tree, facts.target, facts.target_tip, *view.reviewed.get(sid, []))
        view.commits += facts.unpushed
        if view.kind in {"merge", "merge_all", "undo_merge"}:
            view.branch = facts.target or view.branch
        if facts.landed.missing:
            view.warning = words.SURE_LOST
        if facts.clash or facts.same_files or record and record.others:
            view.warning = view.warning or words.SURE_CLASH
        if facts.behind:
            view.warning = view.warning or words.SURE_MOVED
    if changes := work.changes:
        summary = words.sure_changes(changes.files, changes.added, changes.removed)
        item.update(files=changes.files, added=changes.added, removed=changes.removed, summary=summary)
        view.facts.append(summary)
    if view.kind in {"merge", "merge_all", "pull", "pulls", "push", "commit_push", "merge_pr", "squash"}:
        checks = work.checks
        status = checks.state if checks else "none"
        text = words.SURE_CHECKS[status]
        if not view.checks or view.checks["state"] == "passed" or status == "failed":
            view.checks = {"state": status, "text": text, "at": checks.at if checks else None}
        if status == "failed" and checks and checks.failed:
            view.warning = view.warning or words.sure_failed(checks.failed, checks.failed + checks.passed)
        elif status != "passed":
            view.warning = view.warning or words.SURE_CHECK_WARNING[status]
    selected: dict[str, str] | None = None
    proposal = proposal or {}
    if view.kind in {"pull", "pulls"}:
        folders = [folder for repo in record.repos for folder in (repo.path, repo.folder)] if record else []
        scrub = await keeper.requests._project_scrubber(sid, project, session.workspace_path, *folders)
        if scrub is None:
            raise HTTPException(409, words.SURE_UNAVAILABLE)
        if view.kind == "pulls":
            from ..work_multi_requests import OpenAll

            selected = {
                entry.repo_id: clean_said(keeper._scrub_text(sid, scrub(entry.title)))
                for entry in OpenAll.model_validate(proposal).items
            }
        elif isinstance(proposal.get("title"), str):
            view.facts.append(clean_said(keeper._scrub_text(sid, scrub(proposal["title"]))))
    if multi:
        item["multi"] = True
        if view.kind == "push":
            from ..work_multi_requests import PushAll

            selected = {entry.repo_id: "" for entry in PushAll.model_validate(proposal).repos}
        for repo in record.repos:
            if not repo.folder or repo.read_only or repo.kind == "plain":
                continue
            if selected is not None and repo.id not in selected:
                continue
            name = _short(repo.rel_path)
            sending = None
            if selected is not None:
                if title := selected[repo.id]:
                    name = f"{name} · {title}"
                latest = keeper.multi.latest.get(sid)
                if view.kind == "push" and latest and repo.id in latest.applied_repos:
                    sending = repo.target or ""
                else:
                    sending = await git_work.current_branch(repo.folder) or ""
            view.facts.append(name)
            await _tree(repo.folder, view, repo.target or "", sending=sending)
        if view.kind == "merge" and not view.group_merge:
            view.undo, view.reversible = words.sure_undo_merge(view.branch or "main"), True
    else:
        if (view.kind == "merge" and not view.group_merge and facts and facts.target
                and facts.target_tip and not facts.is_on_target and not facts.is_in_main
                and await keeper.lander.clean_target(session.workspace_path, facts.target)):
            view.undo, view.reversible = words.sure_undo_merge(facts.target), True
        await _tree(session.workspace_path, view, record.target if record and record.target else "")
        if view.kind in {"merge", "merge_all"} and sid not in view.approved:
            view.approved[sid] = (None, None, None, None)
        if session.copy_of and os.path.realpath(project) != os.path.realpath(session.workspace_path):
            await _tree(project, view, view.branch)
    item["branch"] = _short(view.branch)


async def _bypass(request: Request, sid: str | None, body: dict[str, Any]) -> View:
    state = request.app.state
    agent = state.agent
    if ("intent" in request.scope or "x-hypergravity-intent" in request.headers
            or "agent" in request.scope or "widget_session" in request.scope):
        raise HTTPException(403, words.INSUFFICIENT_RIGHTS)
    session = await state.db.get_session(sid) if sid else None
    if sid and session is None:
        raise HTTPException(404, words.SURE_UNAVAILABLE)
    if sid and (agent.night_tracks(sid) or await agent.is_rule_session(sid)
                or state.work.live(sid).handover or await state.db.unattended_or_handed_over(sid)):
        raise HTTPException(403, words.INSUFFICIENT_RIGHTS)
    try:
        change = UpdateSessionRequest.model_validate(body) if sid else CreateSessionRequest.model_validate(body)
    except ValueError as exc:
        raise HTTPException(422, words.SURE_UNAVAILABLE) from exc
    mode = change.agent_mode or (session and session.agent_mode)
    if mode != "auto" or change.workspace_path == no_project.QUESTION:
        raise HTTPException(422, words.NOT_OFFERED)
    title = change.title if change.title is not None else session.title if session else ""
    folder = change.workspace_path or (session.workspace_path if session else state.config.default_workspace)
    agent_id = change.agent_id or (session.agent_id if session else "local")
    name = agent._agent_display_name(agent_id) or (words.SURE_LOCAL_MODEL if agent_id == "local" else agent_id)
    title = title.strip() or NEW_SESSION_TITLE
    shown = state.work._scrub_text(sid, title) if sid else agent.nets.out_of("", title)
    path = str(words.SURE_NEW_FOLDER) if folder == no_project.WORK else str(Path(folder).expanduser().resolve())
    view = View("bypass", subject=_short(shown), warning=words.SURE_BYPASS,
                undo=words.SURE_UNDO["bypass"], reversible=True)
    view.facts.extend([view.subject, _short(name), clean_said(path), _short(get_hostname())])
    view.seen.append((title, agent_id, path, session and (session.agent_mode, session.bypass, session.agent_id,
                                                        session.workspace_path, session.title)))
    return view


async def look(
    request: Request, route: str, kind: str, path: dict[str, str], query: dict[str, str], body: dict[str, Any],
) -> View:
    state = request.app.state
    if kind == "bypass":
        return await _bypass(request, path.get("session_id"), body)
    view = View(kind, undo=words.SURE_UNDO.get(kind, words.SURE_NO_UNDO),
                reversible=kind in {"file", "model", "apps", "apps_free", "allow_app", "rights"})
    if kind == "screen":
        device = path["device"]
        row = next((item for item in state.devices.summary() if item["id"] == device), {})
        view.subject = _short(row.get("name") or device)
        view.facts.extend([view.subject, _short(get_hostname()), words.SURE_CONTROL if body.get("mode") == "control" else words.SURE_SEE])
        view.seen.append((row.get("rights"), row.get("kind"), state.screen.version(device)))
        view.undo = words.SURE_SCREEN_END
    if route == "/api/cloud/push":
        folder = body.get("folder")
        if not isinstance(folder, str) or not os.path.isabs(folder):
            raise HTTPException(422, words.SURE_UNAVAILABLE)
        view.facts.append(_short(Path(folder).name))
        await _tree(os.path.realpath(folder), view)
    if kind == "stop_left":
        view.leftovers = await asyncio.to_thread(CommandRegistry.shared().leftovers)
        view.seen.append(view.leftovers)
        view.facts.append(words.LEFT_COMMANDS)
    if kind == "apps" and "session_id" not in path:
        view.subject = _short(get_hostname())
        view.undo = words.SURE_APPS_HERE
    if kind == "apps_free":
        view.subject = _short(get_hostname())
        view.warning = words.SURE_APPS_NEVER if body.get("asks") == "never" else words.SURE_APPS_SERIOUS
        view.undo = words.SURE_APPS_AGAIN
        view.seen.append(state.computer.allowed.asks)
    if kind == "states":
        view.facts.append(words.READ_AGAIN)
    if kind == "pack_git":
        view.subject = _short(str(body.get("path", "")))
        view.undo = words.KEEP_CHECKPOINTS
        view.facts.append(words.LOOSE_OBJECTS)
    if kind == "merge":
        view.undo = words.SURE_REVERT
    if kind == "merge_all" or "group_id" in path:
        view.group_merge = True
        view.undo = words.SURE_REVERT_MANY
    if kind == "restore" and ("session_id" in path or "/checkpoints/" in route):
        view.undo = words.SURE_RESTORE
    if kind == "close_pr":
        view.undo = words.SURE_REOPEN
    if kind in {"pull", "pulls", "reopen_pr"}:
        view.undo = words.SURE_CLOSE
    if kind == "folder":
        view.undo = words.SURE_READD
    if kind == "copy":
        view.undo = words.SURE_COPY_FILES
    if kind in {"disconnect", "device", "unpair"}:
        view.undo = words.SURE_RECONNECT
    if kind == "all_edits":
        view.undo = words.SURE_EDITS
    if kind in {"allow_app", "site", "always", "hook"}:
        view.undo = words.SURE_SESSION_ACCESS
    view.step = route.endswith("/do")
    sid = path.get("session_id")
    if gid := path.get("group_id"):
        from ..groups import GroupNotFound
        from ..work_api import _groups_of
        try:
            group = await (await _groups_of(request)).get(gid)
        except GroupNotFound as exc:
            raise HTTPException(404, words.SURE_UNAVAILABLE) from exc
        view.seen.append(group)
        for part in group.parts:
            if part.session_id:
                await _session(request, view, part.session_id)
        if kind == "merge":
            from ..groups import _project_values, _scrub
            source = await git_work.tip_of(group.project, f"refs/heads/{group.integration_branch}")
            target = await git_work.tip_of(group.project, f"refs/heads/{group.target}")
            if source and target:
                values = await _project_values(group.project)
                try:
                    found = await request.app.state.work.lander.branch_findings(
                        group.project, target, source, task=group.title, scrub=lambda text: _scrub(text, values)
                    )
                except git_run.GitProblem as exc:
                    raise HTTPException(409, words.COULD_NOT_LOOK) from exc
                view.tests = found
                view.group_tests = [source, target, *(f.id for f in found)]
                view.seen.append(view.group_tests)
        view.subject, view.branch = _short(group.title), group.target
        await _tree(group.project, view, group.target)
    if race := path.get("race_id"):
        from ..races import RaceNotFound
        try:
            comparison = await state.races.get(race)
        except RaceNotFound as exc:
            raise HTTPException(404, words.SURE_UNAVAILABLE) from exc
        view.seen.append((comparison.kept_session_id, comparison.loser_removed))
        for entry in comparison.entries:
            if entry.session_id != comparison.kept_session_id and body.get("session_id") in (None, entry.session_id):
                await _session(request, view, entry.session_id)
    if kind == "update_agent":
        from time import monotonic
        from ..agents.adapters import ADAPTERS

        offer = state.agent.agents.offers.get(path["id"])
        if not offer or offer.copy_only or offer.expires < monotonic():
            raise HTTPException(409, words.SURE_CHANGED)
        spec = ADAPTERS[path["id"]]
        view.subject = spec.name
        view.facts.extend([f"{offer.current} → {offer.latest}", offer.command])
        view.seen.append(offer.marks)
    if kind == "install_agent":
        from ..agents.adapters import ADAPTERS

        spec = ADAPTERS.get(path["id"])
        if not spec or not spec.install_command or not spec.install_page:
            raise HTTPException(404, words.SURE_UNAVAILABLE)
        view.subject = spec.name
        view.facts.extend([spec.install_command, spec.install_page])
    if terminal := path.get("terminal_id"):
        if term := await state.db.get_terminal(terminal):
            view.seen.append((term.id, term.status, term.created_at, term.title))
            view.subject, sid = _short(term.title), term.session_id
    if kind in {"account", "agent", "endpoint"} or route == "/api/agents/endpoints/{id}":
        get = {"account": state.db.get_agent_account, "agent": state.db.get_agent_acp,
               "endpoint": state.db.get_agent_endpoint, "keys": state.db.get_agent_endpoint}[kind]
        if item := await get(path["id"]):
            view.seen.append(asdict(item))
            view.subject = _short(getattr(item, "label", None) or item.name)
    if slot := path.get("slot"):
        widget = await state.db.get_agent_widget(slot)
        view.seen.append(widget)
        view.subject = _short(slot)
        if widget:
            view.facts.append(_short(widget.get("title")))
    if kind == "model" and isinstance(body.get("model_id"), str):
        library = getattr(state.lmstudio, "library", None)
        if library and (model := library.get(body["model_id"])):
            view.seen.append(await asyncio.to_thread(_files, Path(model.found.path)))
            view.facts.extend(map(_short, model.found.owners))
    if kind in {"server", "stop_server", "edit_server"}:
        server = await state.tools.server_view(path["id"])
        view.seen.append(server)
        view.subject = _short(server.get("name"))
    if kind == "stop":
        for run in await state.db.list_running_actions():
            if run.pid == body.get("pid"):
                view.seen.append(asdict(run))
                view.subject = _short(run.name)
    if kind in {"enable", "accept_rule"}:
        spec = body.get("spec")
        if isinstance(spec, dict):
            view.subject = _short(spec.get("name"))
        if suggestion := path.get("suggestion_id"):
            view.seen.append(await state.rules_store.get_suggestion(suggestion))
    if kind == "folder":
        view.subject = _short(body.get("path") or query.get("path"))
    if kind == "delete_session" and query.get("undo", "").lower() in {"true", "1", "yes", "on"}:
        view.reversible, view.undo = True, words.SURE_UNDO_SESSION
    if kind == "guest":
        sid = str(body.get("session_id") or "")
        view.facts.extend([_short(body.get("label")), _short(body.get("ttl", "day"))])
    if guest_id := path.get("guest_id"):
        link = await state.guests.get_active_guest(guest_id)
        view.seen.append(link)
        if link:
            sid, view.subject = link["session_id"], _short(link["label"])
    if kind in {"always", "hook", "site", "all_edits"} and (approval := path.get("approval_id") or body.get("asks")):
        asked = await state.db.get_approval(str(approval))
        view.seen.append(asked)
        if asked:
            sid = asked["session_id"]
            view.facts.append(_short(state.work._scrub_text(sid, asked["summary"])))
    if sid:
        await _session(request, view, sid, body)
        if kind == "incoming":
            view.undo = words.SURE_REVERT
            view.facts.append(_short(body.get("branch")) + "  " + _short(body.get("tip"))[:10])
        if kind == "rewind":
            chosen = branches.Rewind.model_validate(body)
            plan, index = await branches.review(request, sid, chosen)
            view.rewind = plan
            view.seen.append((plan, index))
            view.facts.append(words.rewind_point(index + 1))
            view.facts.append(words.REWIND_FILES if chosen.files else words.REWIND_CHAT)
            view.facts.append(words.FORK_MEMORY)
            for name in plan.files:
                view.facts.append(words.rewind_path(name, False, name in plan.removed))
            for name in plan.kept:
                view.facts.append(words.rewind_path(name, True))
            view.undo = words.SAVED_THREAD
            view.reversible = True
        if route.endswith("/git/bring-back"):
            session = await state.db.get_session(sid)
            if session and session.copy_of:
                original = await git_work.current_branch(session.copy_of)
                if original != view.branch or not await git_work.tip_of(session.copy_of, "HEAD@{0}"):
                    view.undo, view.reversible = words.SURE_REVERT, False
                view.branch = original or view.branch
        if kind == "comment":
            for comment in await state.db.list_line_comments(sid):
                if comment.id == path["cid"]:
                    view.seen.append(comment)
                    view.facts.append(_short(comment.path))
        if kind == "discard":
            view.facts.append(_short(body.get("path")))
        if kind == "restore":
            from .. import git_multi
            from ..models import RestoreRequest
            message = RestoreRequest.model_validate(body).message_id
            record = state.work.record_of(sid)
            if record and len(record.repos) >= 2:
                restore = await git_multi.look_back_multi(record.repos, sid, message)
            else:
                restore = await git_work.look_back((await state.db.get_session(sid)).workspace_path, sid, message)
            view.seen.append(restore)
            view.facts.extend(_short(item.path) for item in restore.files)
    if kind == "merge_all":
        view.branch = _short(body.get("target"))
        for item in body.get("sessions") or []:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                raise HTTPException(422, words.SURE_UNAVAILABLE)
            await _session(request, view, item["id"])
    if project := query.get("path") or (body.get("path") if kind in {"publish", "space", "merge_all", "trust", "issue", "link_pr"} else None):
        if not isinstance(project, str):
            raise HTTPException(422, words.SURE_UNAVAILABLE)
        view.facts.append(_short(Path(project).name))
        if kind in {"restore", "publish", "merge_all", "space"}:
            from ..work_api import _checked_project
            root = await _checked_project(project, request)
            await _tree(root, view)
            if kind == "restore" and "id" in path:
                from ..work_checkpoints import RestoreCheckpointRequest
                selected = RestoreCheckpointRequest.model_validate(body)
                preview = await state.work.checkpoints.preview(root, path["id"], selected.files)
                view.checkpoint_tree = preview.tree
                view.seen.append(preview)
                view.facts.extend(_short(change.path) for change in preview.changes)
                if preview.branch_moved:
                    view.warning = words.SURE_MOVED
            if kind == "space":
                for folder in body.get("folders") or []:
                    if not isinstance(folder, str) or not Path(os.path.realpath(os.path.join(root, folder))).is_relative_to(root):
                        raise HTTPException(422, words.SURE_UNAVAILABLE)
                    view.facts.append(_short(folder))
                    view.seen.append(await asyncio.to_thread(_files, Path(root, folder)))
    if route.startswith(("/api/files/dropped/", "/api/env/kept/")):
        try:
            place = await place_for(request, query.get("session"), query.get("project"))
            if place.is_alone:
                raise HTTPException(403, words.SURE_UNAVAILABLE)
            keys = route.startswith("/api/env/")
            saved = await state.losses.list(place) if keys else (await state.files.dropped(place))["dropped"]
            row = next((item for item in saved if item["id"] == path["id"]), None)
            if row is None:
                raise HTTPException(404, words.SURE_UNAVAILABLE)
            view.seen.append(row)
            view.subject = _short(row["path"])
            spot = await asyncio.to_thread(find, place.folder, row["path"], follows=False)
            view.seen.append(_version(Path(spot.full)))
        except Refused as exc:
            raise HTTPException(exc.status, exc.detail) from exc
    if kind in {"file", "keys"} and isinstance(body.get("path"), str):
        try:
            place = await place_for(request, query.get("session"), query.get("project"))
            spot = await asyncio.to_thread(find, place.folder, body["path"], follows=False)
            if place.is_alone or not spot.path:
                raise HTTPException(403, words.SURE_UNAVAILABLE)
            view.seen.append((spot.full, await asyncio.to_thread(_files, Path(spot.full))))
            view.subject = _short(spot.name)
            view.facts.append(_short(spot.path))
            if kind == "keys":
                for field_name in ("set", "remove", "replaces", "take", "everywhere"):
                    if isinstance(names := body.get(field_name), (dict, list)):
                        view.facts.extend(_short(name) for name in names if isinstance(name, str))
        except Refused as exc:
            raise HTTPException(exc.status, exc.detail) from exc
    if device := path.get("device_id") or (request.scope.get("phone") if kind == "unpair" else None):
        record = state.config.devices.get(device, {})
        view.seen.append([record.get(k) for k in ("name", "rights", "allow_terminal", "paired_at")])
        view.subject = _short(record.get("name") or device)
        view.facts.extend([_short(body.get("rights")), _short(body.get("allow_terminal"))])
    if pid := path.get("place_id") or ((body.get("place_id") or body.get("target_place_id")) if kind == "move" else None):
        name = state.places.place_name(str(pid))
        view.facts.append(_short(name or pid))
        view.subject = _short(name or pid)
        if ssh := state.places.get_ssh_place(str(pid)):
            view.seen.append(asdict(ssh))
            view.facts.append(_short(ssh.host))
        if peer := state.places.get_peer(str(pid)):
            view.seen.append((peer.server_id, peer.name, peer.mac_key))
    if route.startswith("/api/agents/mcp"):
        view.seen.append(await state.db.get_mcp_enabled())
    if rule := path.get("rule_id"):
        saved = await state.rules_store.get_rule_state(rule)
        view.seen.append(saved)
        view.subject = _short((saved or {}).get("name") or rule)
    if kind in {"night", "night_task", "stop_night"}:
        if shift := await state.night_store.get_current_shift():
            tasks = await state.night_store.list_tasks(shift_id=shift["id"])
            view.seen.extend([shift, tasks])
            view.facts.extend(_short(t.get("title")) for t in tasks if t.get("state") in ("queued", "waiting"))
    for key in ("model_id", "name", "visibility", "rights", "port", "pid", "until", "target_path", "base", "kind", "scope"):
        if body.get(key) is not None:
            view.facts.append(_short(body[key]))
    if kind in {"always", "revoke"}:
        for field_name in ("add_always_allowed", "no_longer_allowed"):
            commands = body.get(field_name)
            if isinstance(commands, list):
                view.facts.extend(map(_short, commands))
    if view.branch and kind not in {"merge", "merge_all"}:
        view.facts.append(_short(view.branch))
    if kind in GIT | OUTSIDE:
        view.afterwards = words.SURE_ON_MAC
        if kind in OUTSIDE:
            view.afterwards = ", ".join(dict.fromkeys(view.destinations)) or words.SURE_ELSEWHERE
        view.facts.append(view.afterwards)
    if kind == "copy":
        view.afterwards = words.SURE_AFTER_COPY
        view.facts.append(view.afterwards)
    specific = path.get("what") or (body.get("model_id") if kind == "model" else None)
    # Without an owner in it, it is the route of one session. An empty one is the work without a project.
    if kind == "revoke_app" and "owner" in body:
        specific = body.get("what")
        owner, until = str(body["owner"]), str(body.get("until"))
        session = await state.db.get_session(owner, include_deleted=True) if until != "project" else None
        view.facts.append(_short(session.title if session else owner or computer_words.WITHOUT_PROJECT))
        duration = {"run": computer_words.ONCE, "session": computer_words.FOR_THE_TASK,
                    "project": computer_words.IN_THE_PROJECT}
        view.facts.append(duration.get(until, ""))
        for who, grant in state.computer.allowed.grants():
            if (who, grant["until"], grant["what"]) == (owner, until, str(specific).casefold()):
                view.seen.append(grant)
                view.facts.append(_short(specific))
                specific = grant["line"]
                break
    if not view.subject:
        view.subject = _short(body.get("name") or body.get("pid"))
    if specific:
        view.subject = _short(specific)
    if not view.subject:
        view.subject = _short(next(iter(path.values()), None))
    if view.tests:
        if view.checks and view.checks["state"] == "passed":
            view.checks = None
    return view
