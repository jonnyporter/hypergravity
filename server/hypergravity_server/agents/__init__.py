"""Other agents Hypergravity can work with: Claude Code, Codex and Antigravity.

Each runs as the program the person has installed, with their own sign-in. Hypergravity starts
it, writes down what it says and does in the session, and passes its questions on. It never
reads, keeps or sends on anything of the sign-in.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .catalog import LOCAL_AGENT, AgentCatalog
    from .checks import AGENT_NAMES, AgentInfo, AgentModel
    from .process import AgentProblem
    from .turn import AgentTurn, Ending

__all__ = [
    "AGENT_NAMES",
    "LOCAL_AGENT",
    "AgentCatalog",
    "AgentInfo",
    "AgentModel",
    "AgentProblem",
    "AgentTurn",
    "Ending",
]

# Git and the files need `programs` and `adapters` from here, and the agents need Git and the files. So a name is only
# fetched when somebody asks for it: loading one small file of this folder does not load all of it.
_FROM = {
    "LOCAL_AGENT": "catalog",
    "AgentCatalog": "catalog",
    "AGENT_NAMES": "checks",
    "AgentInfo": "checks",
    "AgentModel": "checks",
    "AgentProblem": "process",
    "AgentTurn": "turn",
    "Ending": "turn",
}


def __getattr__(name: str) -> Any:
    if name not in _FROM:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(f".{_FROM[name]}", __name__), name)
    globals()[name] = value
    return value
