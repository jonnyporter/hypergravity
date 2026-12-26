"""Host status is readable on paired devices. Only the Mac changes credentials."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, SecretStr, StrictBool

from .host_keys import INVALID, LOCKED, KeychainError, keys
from .hosts import ADAPTERS, Host, HostProblem
from .hosts.linear import LinearHost
from .local_api import is_this_mac, require_this_mac
from .rights import allow

_PRIVATE = {"Cache-Control": "no-store"}


class KeyChange(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    token: SecretStr | None = None
    account: str | None = None
    url: str | None = None
    clear: StrictBool = False


def _adapter(kind: str) -> Host:
    if kind not in ADAPTERS:
        raise HTTPException(404, INVALID, headers=_PRIVATE)
    return ADAPTERS[kind]


def register_host_routes(app: FastAPI, auth: Callable[..., Any]) -> Callable[[], Awaitable[None]]:
    here = [Depends(auth), Depends(require_this_mac), allow("mac_only")]
    watching: set[str] = set()

    async def describe(host: Host, *, local: bool = True) -> dict[str, Any]:
        sign_in = None
        signed_in = keys.has(host.id) and host.auth_kind == "token"
        state = "signed_in" if signed_in else "signed_out"
        if host.id in keys.unavailable:
            state = "error"
        elif isinstance(host, LinearHost):
            flow = host.sign_in_state()
            if flow and flow.state in ("starting", "waiting"):
                state = "waiting"
                if local:
                    sign_in = {"on": "mac", "state": flow.state, "line": flow.line, "link": flow.link}
            elif flow and flow.state == "failed":
                state = "error"
            elif keys.has(host.id):
                try:
                    signed_in = (await host.status(".")).signed_in
                    state = "signed_in" if signed_in else "signed_out"
                except HostProblem:
                    state = "error"
        elif host.id in watching and host.auth_kind == "cli":
            try:
                status = await host.status(str(app.state.config.default_workspace or "."))
                signed_in = status.signed_in
                state = "signed_in" if signed_in else "waiting" if status.installed else "unavailable"
            except (HostProblem, OSError, TimeoutError):
                state = "error"
        return {
            "sign_in": sign_in,
            "id": host.id, "name": host.name, "priority": host.priority,
            "supports_issues": host.supports_issues, "supports_pull_requests": host.supports_pull_requests,
            "auth_state": state, "cli": host.cli if host.auth_kind == "cli" else None,
            "auth_kind": host.auth_kind, "signed_in": signed_in, "has_token": keys.has(host.id),
            "sign_in_command": host.login_command if host.auth_kind == "cli" else None,
        }

    @app.get("/api/hosts", dependencies=[Depends(auth), allow("look")])
    async def list_hosts(request: Request, response: Response) -> dict[str, Any]:
        response.headers.update(_PRIVATE)
        local = "phone" not in request.scope and is_this_mac(request.client.host if request.client else None)
        return {"hosts": await asyncio.gather(*(describe(host, local=local) for host in ADAPTERS.values()))}

    @app.post("/api/hosts/{kind}/sign-in", dependencies=here)
    async def sign_in(kind: str, response: Response) -> dict[str, Any]:
        response.headers.update(_PRIVATE)
        host = _adapter(kind)
        if isinstance(host, LinearHost):
            try:
                await host.sign_in()
            except (HostProblem, OSError, TimeoutError):
                raise HTTPException(503, INVALID, headers=_PRIVATE) from None
            return await describe(host)
        watching.add(kind)
        return await describe(host)

    @app.delete("/api/hosts/{kind}/sign-in", dependencies=here)
    async def cancel(kind: str, response: Response) -> dict[str, Any]:
        response.headers.update(_PRIVATE)
        watching.discard(kind)
        host = _adapter(kind)
        if isinstance(host, LinearHost):
            await host.cancel_sign_in()
        return await describe(host)

    @app.post("/api/hosts/{kind}/token", dependencies=here)
    async def save_key(kind: str, request: Request, response: Response) -> dict[str, Any]:
        response.headers.update(_PRIVATE)
        host = _adapter(kind)
        # The default validation error includes the submitted value.
        try:
            raw = await request.body()
            if len(raw) > 16384:
                raise ValueError
            change = KeyChange.model_validate_json(raw)
            if change.clear and change.token is None:
                if isinstance(host, LinearHost):
                    await host.sign_out()
                else:
                    keys.clear(kind)
            else:
                if isinstance(host, LinearHost):
                    raise ValueError
                token = change.token.get_secret_value().strip() if change.token else ""
                if change.clear or not re.fullmatch(r"[!-~]{8,4096}", token):
                    raise ValueError
                if change.account and not re.fullmatch(r"[\w.@-]{1,100}", change.account):
                    raise ValueError
                keys.save(kind, token, change.url, change.account)
        except ValueError:
            raise HTTPException(422, INVALID, headers=_PRIVATE) from None
        except (KeychainError, OSError, HostProblem):
            raise HTTPException(503, LOCKED, headers=_PRIVATE) from None
        return {"id": kind, "has_token": keys.has(kind)}

    async def close() -> None:
        for host in ADAPTERS.values():
            if isinstance(host, LinearHost):
                await host.cancel_sign_in()

    return close
