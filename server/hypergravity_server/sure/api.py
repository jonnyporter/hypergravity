"""Read-only previews and one-use confirmations for writes from current clients."""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import unquote, urlsplit

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field
from starlette.datastructures import QueryParams
from starlette.routing import Match

from .. import git_work, words
from ..computer.allowed import ASKS
from ..computer.tools import COMPUTER_TOOLS
from ..git_run import GitProblem
from ..rights import allow, caller_rights, require_rights, route_scopes
from ..terminal_api import require_terminal_access
from .actions import CONDITIONAL, ROUTES, SESSION_WRITES, action, enabled
from .look import look

CLIENT = "x-hypergravity-sure"
CODE = "x-hypergravity-code"
PRIVATE = {"Cache-Control": "no-store"}


class Proposed(BaseModel, extra="forbid"):
    method: Literal["POST", "PUT", "PATCH", "DELETE"]
    path: str = Field(pattern=r"^/api/", max_length=16384)
    body: dict[str, Any] | None = None


@dataclass(frozen=True)
class Receipt:
    until: float
    request: bytes
    facts: bytes
    targets: bytes


class Confirm(Exception):
    def __init__(self, facts: dict[str, Any]) -> None:
        self.facts = facts


class Confirmations:
    def __init__(self) -> None:
        self._key = secrets.token_bytes(32)
        self._codes: dict[str, Receipt] = {}

    def _digest(self, value: Any) -> bytes:
        def data(item: Any) -> Any:
            if isinstance(item, BaseModel):
                return item.model_dump(mode="json")
            raise TypeError(type(item).__name__)

        raw = json.dumps(value, default=data, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        return hashlib.blake2s(raw.encode(), key=self._key).digest()

    async def preview(self, request: Request, proposed: Proposed) -> dict[str, Any]:
        target = urlsplit(proposed.path)
        if target.fragment or target.path == "/api/sure":
            raise HTTPException(422, words.SURE_UNAVAILABLE)
        scope = {**request.scope, "path": unquote(target.path), "method": proposed.method, "root_path": ""}
        for route in request.app.routes:
            if not isinstance(route, APIRoute):
                continue
            matched, child = route.matches(scope)
            if matched == Match.FULL:
                require_rights(request, route_scopes(route)[0])
                return await self._inspect(request, route, proposed.method, child["path_params"],
                                           QueryParams(target.query), proposed.body or {}, preview=True)
        raise HTTPException(404, words.SURE_UNAVAILABLE)

    async def guard(self, request: Request, *, again: bool = False) -> None:
        if again and not hasattr(request.state, "receipt"):
            return
        route = request.scope["route"]
        label = f"{request.method} {route.path}"
        unattended = label in {"POST /api/rules", "PATCH /api/rules/{rule_id}", "POST /api/night/tasks",
                               "POST /api/groups", "POST /api/groups/propose", "PATCH /api/groups/{group_id}",
                               "POST /api/races"}
        legacy = CLIENT not in request.headers and CODE not in request.headers
        if legacy and not unattended and label not in SESSION_WRITES and label != "PATCH /api/screen/{device}":
            return
        if not unattended and label not in ROUTES.keys() | CONDITIONAL:
            if CODE in request.headers:
                self._codes.pop(request.headers[CODE], None)
                raise HTTPException(409, words.SURE_CHANGED)
            return
        try:
            body = await request.json() if await request.body() else {}
        except ValueError as exc:
            raise HTTPException(422, words.SURE_UNAVAILABLE) from exc
        if body is None:
            body = {}
        if not isinstance(body, dict):
            raise HTTPException(422, words.SURE_UNAVAILABLE)
        if unattended:
            spec = body.get("spec")
            rights = spec.get("may_do") if isinstance(spec, dict) else None
            if body.get("bypass") or isinstance(rights, dict) and (rights.get("bypass") or rights.get("mode") == "bypass"):
                raise HTTPException(403, words.INSUFFICIENT_RIGHTS)
            if legacy:
                return
        await self._inspect(request, route, request.method, request.path_params, request.query_params, body, preview=False, again=again)

    async def _inspect(
        self, request: Request, route: APIRoute, method: str, params: dict[str, str],
        query: QueryParams, body: dict[str, Any], *, preview: bool, again: bool = False,
    ) -> dict[str, Any]:
        label = f"{method} {route.path}"
        if any(dep.call is require_terminal_access for dep in route.dependant.dependencies):
            require_terminal_access(request)
        kind = action(label, params, body)
        code = request.headers.get(CODE)
        previous = getattr(request.state, "receipt", None) if again else None
        if previous is None and code and not preview:
            previous = self._codes.pop(code, None)
        if kind == "commit" or kind is None and label.endswith("/git/commit"):
            require_rights(request, "all")
            session = await request.app.state.db.get_session(params["session_id"])
            if not session:
                raise HTTPException(404, words.SURE_UNAVAILABLE)
            branch = await git_work.current_branch(session.workspace_path)
            record = request.app.state.work.record_of(session.id)
            target = record and record.target or await git_work._main_branch(session.workspace_path)
            kind = "commit" if branch and branch == target else None
        if kind == "apps" and "session_id" in params and request.app.state.computer.allowed.is_on_here:
            # Only back to what holds for every session. Which app it may use is asked in any case.
            kind = None
        if kind == "apps_free" and ASKS.index(str(body["asks"])) <= ASKS.index(request.app.state.computer.allowed.asks):
            # Asking more often, or as often as before, gives nobody anything. The switch beside it still counts.
            kind = "apps" if enabled(body.get("is_on")) else None
        if kind == "all_edits" and (asked := await request.app.state.db.get_approval(params["approval_id"])):
            # For an app this is the plain yes to the question that is on the screen, and it ends with the session.
            kind = None if asked["tool_name"] in COMPUTER_TOOLS else kind
        if kind == "external":
            row = await request.app.state.db.get_external_mcp_request(params["id"])
            kind = "merge" if row and row["kind"] == "bring_in" else None
            if kind:
                require_rights(request, "all")
                params = {**params, "session_id": row["session_id"]}
        if kind is None:
            if code and not preview:
                raise HTTPException(409, words.SURE_CHANGED)
            return {"required": False}
        if route.path.endswith("/do") or "approval_id" in params:
            require_rights(request, "all")
        caller = (caller_rights(request), request.scope.get("phone"))
        identity = self._digest((caller, label, params, sorted(query.multi_items()), dict(query), body))
        try:
            view = await look(request, route.path, kind, params, dict(query), body)
        except (GitProblem, OSError, ValueError) as exc:
            raise HTTPException(409, words.SURE_UNAVAILABLE) from exc
        require_rights(request, route_scopes(route)[0])
        if route.path.endswith("/do") or "approval_id" in params or label.endswith("/mcp/requests/{id}"):
            require_rights(request, "all")
        shown = view.show(structured=request.headers.get("X-Hypergravity-Test-Diff") == "1")
        now = time.monotonic()
        facts, targets = self._digest((view.seen, shown)), self._digest(view.targets)
        if previous and previous.until > now:
            if (previous.request, previous.facts, previous.targets) == (identity, facts, targets):
                request.state.leftovers = view.leftovers
                request.state.receipt = previous
                request.state.checkpoint_tree = view.checkpoint_tree
                request.state.rewind = view.rewind
                request.state.group_tests = view.group_tests
                request.state.reviewed_tests = view.reviewed
                for sid, ids in view.reviewed.items():
                    await request.app.state.work.saw_tests(sid, ids)
                request.state.confirmed = view.approved
                request.state.push = view.push
                return shown
            moved = targets != previous.targets and identity == previous.request
            shown["warning_code"] = "moved" if moved else "changed"
            shown["warning"] = "\n".join(filter(None, [shown["warning"] if view.tests else None, words.SURE_MOVED if moved else words.SURE_CHANGED]))
        elif code and not preview:
            shown["warning_code"] = "expired"
            shown["warning"] = "\n".join(filter(None, [shown["warning"] if view.tests else None, words.SURE_EXPIRED]))
        while self._codes:
            oldest = next(iter(self._codes))
            if len(self._codes) < 1024 and self._codes[oldest].until > now:
                break
            del self._codes[oldest]
        fresh = secrets.token_urlsafe(18)
        self._codes[fresh] = Receipt(now + 300, identity, facts, targets)
        shown["code"] = fresh
        if not preview:
            raise Confirm(shown)
        return shown


def register_sure_routes(app: FastAPI, require_auth: Callable[..., Any]) -> None:
    app.state.sure = Confirmations()

    @app.post("/api/sure", dependencies=[Depends(require_auth), allow("look")])
    async def preview(body: Proposed, request: Request) -> JSONResponse:
        return JSONResponse(await app.state.sure.preview(request, body), headers=PRIVATE)

    @app.exception_handler(Confirm)
    async def confirm(request: Request, exc: Confirm) -> JSONResponse:
        return JSONResponse({"detail": words.SURE_NEEDS_YES, "sure": exc.facts}, status_code=409, headers=PRIVATE)
