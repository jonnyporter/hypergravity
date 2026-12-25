"""Other agents Hypergravity can work with: Claude Code, Codex and Antigravity.

Each runs as the program the person has installed, with their own sign-in. Hypergravity starts
it, writes down what it says and does in the session, and passes its questions on. It never
reads, keeps or sends on anything of the sign-in.
"""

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
