"""The routes for the agents on this Mac: which there are, and signing in to one."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Path, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .agents import AgentCatalog, AgentInfo, AgentProblem
from .agents.setup import Where
from .models import AGENT_ID_PATTERN, is_valid_agent_id

AgentId = Annotated[str, Path(pattern=AGENT_ID_PATTERN)]


class SignInRequest(BaseModel):
    # Where the person is: at this Mac, or with another device in the hand.
    on: Where


async def _checked_agent_id(id: str, catalog: AgentCatalog) -> str:
    if not is_valid_agent_id(id) or not await catalog.knows(id):
        raise HTTPException(status_code=422, detail="Invalid agent ID.")
    return id


def register_agent_routes(app: FastAPI, require_auth: Callable[..., Any]) -> None:
    guards = [Depends(require_auth)]

    @app.get("/api/agents", dependencies=guards)
    async def list_agents(
        request: Request, again: bool = False, in_view: bool = False
    ) -> dict[str, Any]:
        """The other agents on this Mac. Answers at once, and says which it still looks at.

        With `in_view`, which a screen says that has the list of agents open, it also notices by
        itself when somebody has signed in somewhere else. `again` is for a button."""
        catalog: AgentCatalog = request.app.state.agent.agents
        infos = await catalog.look(again=again, in_view=in_view)
        return {"agents": [info.model_dump() for info in infos]}

    @app.post("/api/agents/{id}/sign-in", dependencies=guards, response_model=AgentInfo)
    async def sign_in(id: AgentId, body: SignInRequest, request: Request) -> Any:
        """Starts the maker's own way to sign in, and answers once there is a page or a code."""
        catalog: AgentCatalog = request.app.state.agent.agents
        try:
            return await catalog.sign_in(await _checked_agent_id(id, catalog), body.on)
        except AgentProblem as exc:
            return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.delete("/api/agents/{id}/sign-in", dependencies=guards, response_model=AgentInfo)
    async def stop_signing_in(id: AgentId, request: Request) -> Any:
        """Also takes away what is said about one that did not work out."""
        catalog: AgentCatalog = request.app.state.agent.agents
        try:
            return await catalog.stop_signing_in(await _checked_agent_id(id, catalog))
        except AgentProblem as exc:
            return JSONResponse(status_code=409, content={"detail": str(exc)})
