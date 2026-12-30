"""HTTP routes for project actions, copy setup status/retry, and disk-space cleanup."""

from __future__ import annotations

import asyncio
import hmac
import logging
import os
import subprocess
import threading
import uuid
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from . import copy_setup, git_run, words
from .agents.programs import search_path, surroundings
from .clients import is_this_mac
from .db import Database
from .engine import EngineProblem
from .files.hiding import Values, without_secrets
from .git_work import is_our_copy, project_of
from .local_api import require_this_mac
from .models import SessionSummary
from .platform.desktop import shell_for_scripts
from .project_config import (
    ConfigConflict,
    ProjectAction,
    action_trust_hash,
    layout_trust_hash,
    load_actions,
    read_t3_config,
    validate_preview_url,
    write_t3_script,
)
from .projects import Projects
from .rights import allow, writable_session
from .starting import own_group
from .terminal_api import has_terminal_access, require_terminal_access
from .tools import without_secrets as without_secret_env
from .work_projects import UNVERIFIED_STARTED_PREFIX, Program, matches_launch

logger = logging.getLogger(__name__)

_ACTION_TIMEOUT_SECONDS = 300.0
_DETACHED_SETTLE_SECONDS = 0.05
_DETACHED_START_PROBES = 3


class AddActionRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    path: str = Field(min_length=1, max_length=4096)
    name: str = Field(min_length=1, max_length=80)
    command: str = Field(min_length=1, max_length=2000)
    preview_url: str | None = Field(default=None, max_length=2048)
    run_on_create: bool = False
    is_async: bool = Field(default=False, alias="async")
    stop_on_settle: bool = False
    run_on_settle: bool = False
    auto_open_preview: bool = False


class RunActionRequest(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    session_id: str | None = Field(default=None, max_length=128)
    trust_hash: str | None = Field(default=None, max_length=128)


class ClearSpaceRequest(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    folders: list[str] = Field(default_factory=list, max_length=1000)
    confirm: bool = Field(default=False, strict=True)


class RetrySetupRequest(BaseModel):
    trust_hashes: list[str] = Field(default_factory=list, max_length=100)


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


def _is_remote(request: Request) -> bool:
    return "phone" in request.scope or not is_this_mac(
        request.client.host if request.client else None
    )


async def _known_roots(request: Request) -> tuple[set[str], set[str]]:
    state = request.app.state
    sessions = await state.db.list_sessions()
    known = {os.path.realpath(state.work.project_of(session)) for session in sessions}
    copies = {
        os.path.realpath(session.workspace_path) for session in sessions if session.is_in_copy
    }
    return known, copies


async def _checked_project_path(path: str, request: Request) -> str:
    if not path or "\0" in path:
        raise HTTPException(status_code=404, detail=words.NO_SUCH_FOLDER)
    folder = Path(path).expanduser()
    if _is_remote(request):
        known, copies = await _known_roots(request)
        if not folder.is_absolute():
            raise HTTPException(status_code=403, detail=words.NO_KNOWN_PROJECT)
        resolved = Path(os.path.realpath(folder))
        if not any(
            resolved == Path(allowed) or resolved.is_relative_to(Path(allowed))
            for allowed in known | copies
        ):
            raise HTTPException(status_code=403, detail=words.NO_KNOWN_PROJECT)
        if not folder.is_dir():
            raise HTTPException(status_code=404, detail=words.NO_SUCH_FOLDER)
        root = os.path.realpath(await project_of(str(folder)))
        if root not in known:
            raise HTTPException(status_code=403, detail=words.NO_KNOWN_PROJECT)
        return root
    if not folder.is_absolute() or not folder.is_dir():
        raise HTTPException(status_code=404, detail=words.NO_SUCH_FOLDER)
    return os.path.realpath(await project_of(str(folder)))


async def _checked_session(session_id: str, request: Request) -> SessionSummary:
    database: Database = request.app.state.db
    session = await database.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if _is_remote(request):
        known, _ = await _known_roots(request)
        if os.path.realpath(request.app.state.work.project_of(session)) not in known:
            raise HTTPException(status_code=403, detail=words.NO_KNOWN_PROJECT)
    return session


def _ports_from_preview(preview_url: str | None) -> list[int]:
    valid = validate_preview_url(preview_url)
    if valid is None:
        return []
    try:
        port = urlparse(valid).port
    except ValueError:
        return []
    return [port] if port is not None else []


def _elapsed_seconds(started_at: str) -> int:
    raw = started_at.removeprefix(UNVERIFIED_STARTED_PREFIX)
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError:
        return 0
    if parsed.tzinfo is None:
        return 0
    return max(0, int((datetime.now(UTC) - parsed.astimezone(UTC)).total_seconds()))


async def _load_merged_values(folders: Sequence[str]) -> Values:
    values = Values()
    for folder in dict.fromkeys(os.path.realpath(path) for path in folders if path):
        loaded = await copy_setup._load_project_values(folder)
        copy_setup._merge_values(values, loaded)
    return values


async def _worktree_root(path: str) -> str:
    if os.path.isdir(path):
        top = await git_run.ask(path, "rev-parse", "--show-toplevel")
        if top:
            return os.path.realpath(top)
    return os.path.realpath(path)


def _serialize_action(
    action: ProjectAction,
    *,
    trusted: bool,
    running: dict[str, Any] | None,
) -> dict[str, Any]:
    return {
        "id": action.id,
        "name": action.name,
        "command": action.command,
        "source": action.source,
        "trusted": trusted,
        "trust_hash": action.trust_hash,
        "run_on_create": action.run_on_create,
        "async": action.is_async,
        "stop_on_settle": action.stop_on_settle,
        "run_on_settle": action.run_on_settle,
        "preview_url": validate_preview_url(action.preview_url),
        "auto_open_preview": action.auto_open_preview,
        "running": running,
    }


def _hash_matches(actual: str, expected: str) -> bool:
    return bool(actual) and actual.isascii() and hmac.compare_digest(actual, expected)


def _spawn_detached(command: str, cwd: str, env: dict[str, str]) -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        shell_for_scripts(command, environ=env),
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        **own_group(),
    )


def register_actions_routes(
    app: FastAPI, require_auth: Callable[..., Awaitable[None]]
) -> None:
    look_guards = [Depends(require_auth), allow("look"), Depends(_no_store)]
    mac_guards = [
        Depends(require_auth),
        Depends(require_this_mac),
        allow("mac_only"),
        Depends(_no_store),
    ]
    terminal_guards = [
        Depends(require_auth),
        allow("all"),
        Depends(require_terminal_access),
        Depends(_no_store),
    ]

    @app.get("/api/project/actions", dependencies=look_guards)
    async def get_project_actions(
        request: Request,
        path: str = Query(..., min_length=1, max_length=4096),
    ) -> dict[str, Any]:
        root = await _checked_project_path(path, request)
        database: Database = request.app.state.db
        projects: Projects = request.app.state.projects
        loaded = await asyncio.to_thread(load_actions, root)
        approved = projects.of(root).approved_actions
        warnings = list(loaded.warnings)
        stored_rows = await database.list_running_actions(root)

        live_by_key: dict[tuple[int, str], Program] = {}
        live_by_pid: dict[int, list[Program]] = {}
        engine_ok = True
        if stored_rows:
            try:
                programs = await request.app.state.work.projects.running_strict([root])
                for program in programs:
                    live_by_key[(program.pid, program.started_at)] = program
                    live_by_pid.setdefault(program.pid, []).append(program)
            except EngineProblem:
                engine_ok = False
                warnings.append(words.ENGINE_UNAVAILABLE)

        running_by_action: dict[str, dict[str, Any]] = {}
        for row in stored_rows:
            if engine_ok:
                if row.started_at.startswith(UNVERIFIED_STARTED_PREFIX):
                    prog = next(
                        (
                            item
                            for item in live_by_pid.get(row.pid, ())
                            if matches_launch(item, row.folder, row.started_at)
                        ),
                        None,
                    )
                    if prog is None:
                        await database.delete_running_action(row.id)
                        continue
                    await database.save_running_action(
                        id=row.id,
                        project=row.project,
                        session_id=row.session_id,
                        folder=row.folder,
                        action_id=row.action_id,
                        name=row.name,
                        command=row.command,
                        preview_url=row.preview_url,
                        pid=row.pid,
                        started_at=prog.started_at,
                        created_at=row.created_at,
                    )
                    running_info = {
                        "pid": row.pid,
                        "started_at": prog.started_at,
                        "ports": list(prog.ports),
                        "seconds": prog.seconds,
                    }
                else:
                    prog = live_by_key.get((row.pid, row.started_at))
                    if prog is None:
                        await database.delete_running_action(row.id)
                        continue
                    running_info = {
                        "pid": row.pid,
                        "started_at": row.started_at,
                        "ports": list(prog.ports),
                        "seconds": prog.seconds,
                    }
            else:
                running_info = {
                    "pid": row.pid,
                    "started_at": row.started_at,
                    "ports": _ports_from_preview(row.preview_url),
                    "seconds": _elapsed_seconds(row.started_at),
                }
            running_by_action[row.action_id] = running_info

        actions = [
            _serialize_action(
                action,
                trusted=_hash_matches(approved.get(action.id, ""), action.trust_hash),
                running=running_by_action.get(action.id),
            )
            for action in loaded.actions
        ]
        return {"source": loaded.source, "actions": actions, "warnings": warnings}

    @app.post("/api/project/actions", dependencies=mac_guards)
    async def add_project_action(body: AddActionRequest, request: Request) -> dict[str, Any]:
        root = await _checked_project_path(body.path, request)
        try:
            action = await asyncio.to_thread(
                write_t3_script,
                root,
                name=body.name,
                command=body.command,
                preview_url=body.preview_url,
                run_on_create=body.run_on_create,
                is_async=body.is_async,
                stop_on_settle=body.stop_on_settle,
                run_on_settle=body.run_on_settle,
                auto_open_preview=body.auto_open_preview,
            )
        except ConfigConflict as exc:
            raise HTTPException(status_code=exc.status, detail=exc.detail) from exc
        return _serialize_action(action, trusted=False, running=None)

    @app.post("/api/project/actions/{action_id}/run", dependencies=terminal_guards)
    async def run_project_action(
        action_id: str,
        body: RunActionRequest,
        request: Request,
    ) -> dict[str, Any]:
        root = await _checked_project_path(body.path, request)
        database: Database = request.app.state.db
        projects: Projects = request.app.state.projects
        cwd = root
        if body.session_id is not None:
            session = await _checked_session(body.session_id, request)
            if os.path.realpath(request.app.state.work.project_of(session)) != root:
                raise HTTPException(status_code=403, detail=words.NO_KNOWN_PROJECT)
            cwd = os.path.realpath(session.workspace_path)
            if not os.path.isdir(cwd):
                raise HTTPException(status_code=409, detail=words.NO_SUCH_FOLDER)

        loaded = await asyncio.to_thread(load_actions, root)
        if loaded.config.malformed:
            raise HTTPException(status_code=409, detail=words.BAD_T3_JSON)
        action = next((item for item in loaded.actions if item.id == action_id), None)
        if action is None:
            raise HTTPException(status_code=404, detail="Action not found")

        preview_url = validate_preview_url(action.preview_url)
        expected_hash = action_trust_hash(
            action.command,
            root,
            layout=loaded.config.worktree_layout,
            preview_url=preview_url,
        )
        if body.trust_hash is not None and not _hash_matches(body.trust_hash, expected_hash):
            raise HTTPException(
                status_code=403,
                detail="This action changed since you last opened it. Review and approve it again.",  # words: draft
            )
        approved = projects.of(root).approved_actions.get(action.id, "")
        if not _hash_matches(approved, expected_hash):
            if body.trust_hash is None:
                raise HTTPException(
                    status_code=403,
                    detail="This action needs approval. Review and approve it before running.",  # words: draft
                )
            await projects.update(
                root,
                lambda cur: cur.model_copy(
                    update={"approved_actions": {**cur.approved_actions, action.id: expected_hash}}
                ),
            )

        if preview_url is not None or action.is_async:
            env = without_secret_env(surroundings(await search_path()))
            env["T3CODE_PROJECT_ROOT"] = root
            env["T3CODE_WORKTREE_PATH"] = cwd
            env["GIT_TERMINAL_PROMPT"] = "0"
            try:
                proc = await asyncio.to_thread(_spawn_detached, action.command, cwd, env)
            except OSError as exc:
                raise HTTPException(status_code=500, detail=str(exc)) from exc
            launched = datetime.now(UTC)
            await asyncio.sleep(_DETACHED_SETTLE_SECONDS)
            exit_code = proc.poll()
            if exit_code is not None:
                return {
                    "id": action.id,
                    "status": "completed" if exit_code == 0 else "failed",
                    "exit_code": exit_code,
                    "running": None,
                }
            # Reap the detached child when it exits without terminating it on helper shutdown.
            threading.Thread(
                target=proc.wait,
                name=f"hg-reap-{proc.pid}",
                daemon=True,
            ).start()
            started_at = (
                f"{UNVERIFIED_STARTED_PREFIX}{launched.strftime('%Y-%m-%dT%H:%M:%S.%fZ')}"
            )
            ports = _ports_from_preview(preview_url)
            seconds = 0
            for attempt in range(_DETACHED_START_PROBES):
                if attempt:
                    await asyncio.sleep(_DETACHED_SETTLE_SECONDS)
                try:
                    programs = await request.app.state.work.projects.running_strict([root])
                except EngineProblem:
                    break
                matched = next((prog for prog in programs if prog.pid == proc.pid), None)
                if matched is not None:
                    started_at = matched.started_at
                    ports = list(matched.ports)
                    seconds = matched.seconds
                    break
            await database.save_running_action(
                id=uuid.uuid4().hex,
                project=root,
                session_id=body.session_id,
                folder=cwd,
                action_id=action.id,
                name=action.name,
                command=action.command,
                preview_url=preview_url,
                pid=proc.pid,
                started_at=started_at,
            )
            from .preview.proxy import invalidate_port_cache

            invalidate_port_cache(request.app.state.work.projects, project=root)
            return {
                "id": action.id,
                "status": "running",
                "exit_code": None,
                "running": {
                    "pid": proc.pid,
                    "started_at": started_at,
                    "ports": ports,
                    "seconds": seconds,
                },
            }

        values = await _load_merged_values((root, cwd))
        outcome = await copy_setup._run_shell_command(
            action.command,
            cwd=cwd,
            project_root=root,
            copy_path=cwd,
            label=action.name,
            values=values,
            timeout=_ACTION_TIMEOUT_SECONDS,
        )
        fresh_values = await _load_merged_values((root, cwd))
        copy_setup._merge_values(values, fresh_values)
        combined = "\n".join(part for part in (outcome.stdout, outcome.stderr) if part)
        raw_output = combined or outcome.error or ""
        scrubbed = without_secrets(values.out_of(raw_output)) if raw_output else ""
        return {
            "id": action.id,
            "status": "completed" if outcome.code == 0 else "failed",
            "exit_code": outcome.code,
            "output": scrubbed,
            "running": None,
        }

    @app.get("/api/project/space", dependencies=look_guards)
    async def get_project_space(
        request: Request,
        path: str = Query(..., min_length=1, max_length=4096),
    ) -> dict[str, Any]:
        root = await _checked_project_path(path, request)
        report = await copy_setup.scan_space(root)
        return report.model_dump(by_alias=True)

    @app.post("/api/project/space/clear", dependencies=terminal_guards)
    async def clear_project_space(body: ClearSpaceRequest, request: Request) -> dict[str, Any]:
        root = await _checked_project_path(body.path, request)
        try:
            result = await copy_setup.clear_space(
                root,
                body.folders,
                confirm=body.confirm,
                running_strict=request.app.state.work.projects.running_strict,
            )
        except copy_setup.SpaceConflict as exc:
            raise HTTPException(status_code=exc.status, detail=exc.detail) from exc
        return result.model_dump()

    @app.get("/api/sessions/{session_id}/setup", dependencies=look_guards)
    async def get_session_setup(session_id: str, request: Request) -> dict[str, Any]:
        session = await _checked_session(session_id, request)
        database: Database = request.app.state.db
        row = await database.get_copy_setup_run_for_session(session.id)
        if row is None and session.is_in_copy:
            row = await database.get_copy_setup_run(await _worktree_root(session.workspace_path))
        if row is None:
            return {
                "copy_path": os.path.realpath(session.workspace_path) if session.is_in_copy else "",
                "session_id": session.id,
                "state": "idle",
                "step": None,
                "line": "",
                "missing": [],
                "terminal_id": None,
                "updated_at": "",
            }
        pending = []
        if session.is_in_copy and session.copy_of and has_terminal_access(request):
            root = request.app.state.work.project_of(session)
            config = await asyncio.to_thread(read_t3_config, root)
            chosen = request.app.state.projects.of(root)
            layout = config.worktree_layout
            if layout and layout.create:
                stamp = layout_trust_hash("create", layout.create, root)
                if chosen.approved_layout.get("create") != stamp:
                    pending.append({"command": layout.create, "trust_hash": stamp})
            for action in config.scripts:
                if action.run_on_create and chosen.approved_actions.get(action.id) != action.trust_hash:
                    pending.append({"command": action.command, "trust_hash": action.trust_hash,
                                    "preview_url": action.preview_url})
        return {
            "pending_commands": pending,
            "copy_path": row.copy_path,
            "session_id": row.session_id,
            "state": row.state,
            "step": row.step,
            "line": row.line,
            "missing": list(row.missing),
            "terminal_id": row.terminal_id,
            "updated_at": row.updated_at,
        }

    @app.post("/api/sessions/{session_id}/setup/retry", dependencies=[*terminal_guards, Depends(writable_session)])
    async def retry_session_setup(
        session_id: str,
        request: Request,
        body: RetrySetupRequest | None = None,
    ) -> dict[str, Any]:
        session = await _checked_session(session_id, request)
        if not session.is_in_copy or session.copy_of is None:
            raise HTTPException(
                status_code=409,
                detail="This session doesn’t use its own copy.",  # words: draft
            )
        project_root = os.path.realpath(await project_of(session.copy_of))
        copy_path = await _worktree_root(session.workspace_path)
        if (not is_our_copy(copy_path) or not os.path.isdir(copy_path)
                or await project_of(copy_path) != project_root):
            raise HTTPException(status_code=409, detail=words.NO_SUCH_FOLDER)
        trust_hashes = body.trust_hashes if body is not None else []
        if trust_hashes:
            cfg = await asyncio.to_thread(read_t3_config, project_root)
            if not cfg.malformed:
                new_actions: dict[str, str] = {}
                new_layout: dict[str, str] = {}
                for script in cfg.scripts:
                    if not script.run_on_create:
                        continue
                    expected = action_trust_hash(
                        script.command,
                        project_root,
                        layout=cfg.worktree_layout,
                        preview_url=script.preview_url,
                    )
                    if any(_hash_matches(given, expected) for given in trust_hashes):
                        new_actions[script.id] = expected
                if cfg.worktree_layout is not None and cfg.worktree_layout.create:
                    expected_create = layout_trust_hash(
                        "create", cfg.worktree_layout.create, project_root
                    )
                    if any(_hash_matches(given, expected_create) for given in trust_hashes):
                        new_layout["create"] = expected_create
                if not new_actions and not new_layout:
                    raise HTTPException(status_code=403, detail="Setup commands changed. Review them again before approving.")  # words: draft
                await request.app.state.projects.update(
                    project_root,
                    lambda cur: cur.model_copy(
                        update={
                            "approved_actions": {**cur.approved_actions, **new_actions},
                            "approved_layout": {**cur.approved_layout, **new_layout},
                        }
                    ),
                )
        run = await request.app.state.work.setup_copy(
            project_root, copy_path, session_id=session.id
        )
        return {
            "copy_path": run.copy_path,
            "session_id": run.session_id,
            "state": run.state,
            "step": run.step,
            "line": run.line,
            "missing": list(run.missing),
            "warnings": list(run.warnings),
            "terminal_id": run.terminal_id,
            "updated_at": run.updated_at,
        }
