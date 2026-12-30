"""Registry of built-in coding agents and how Hypergravity finds and checks them."""

from __future__ import annotations

import sys
from dataclasses import dataclass, replace
from typing import Literal

DriverKind = Literal["claude", "codex", "acp", "pi", "muse"]
AccountEnvKind = Literal["claude", "codex", "xdg"]
Version = tuple[int, ...]


@dataclass(frozen=True)
class AdapterSpec:
    """Static details for one built-in agent."""

    id: str
    name: str
    program: str
    driver_kind: DriverKind
    acp_args: tuple[str, ...] = ()
    # Core agents appear even when not installed; others appear once discovered.
    always_shown: bool = False
    oldest: Version = (0, 0, 0)
    tried: Version = (0, 0, 0)
    install_page: str | None = None
    install_command: str | None = None
    sign_in: tuple[str, ...] = ()
    update_command: str | None = None
    account_env: AccountEnvKind | None = None
    supports_helpers: bool = False


# Exact CLI flags, update commands, and env isolation for opencode, kiro, copilot,
# and grok still need checking against the real CLIs (see docs/plan/workers.md section 8).
ADAPTERS: dict[str, AdapterSpec] = {
    "claude": AdapterSpec(
        id="claude",
        name="Claude Code",
        program="claude",
        driver_kind="claude",
        always_shown=True,
        oldest=(2, 1, 111),
        tried=(2, 1, 352),
        install_page="https://code.claude.com/docs/en/setup",
        install_command="curl -fsSL https://claude.ai/install.sh | bash",
        sign_in=("auth", "login"),
        account_env="claude",
        supports_helpers=True,
    ),
    "codex": AdapterSpec(
        id="codex",
        name="Codex",
        program="codex",
        driver_kind="codex",
        always_shown=True,
        oldest=(0, 156, 0),
        tried=(0, 180, 0),
        install_page="https://chatgpt.com/download",
        install_command="curl -fsSL https://chatgpt.com/codex/install.sh | sh",
        sign_in=("login",),
        account_env="codex",
        supports_helpers=True,
    ),
    "antigravity": AdapterSpec(
        id="antigravity",
        name="Antigravity",
        program="agy",
        driver_kind="acp",
        acp_args=("acp",),
        always_shown=True,
        oldest=(1, 5, 1),
        tried=(1, 6, 4),
        install_page="https://antigravity.google/docs/getting-started?tab=cli",
        install_command="curl -fsSL https://antigravity.google/cli/install.sh | bash",
        sign_in=("login",),
    ),
    "opencode": AdapterSpec(
        id="opencode",
        install_page="https://opencode.ai/docs/",
        install_command="curl -fsSL https://opencode.ai/v2/install | bash",
        name="OpenCode",
        program="opencode",
        driver_kind="acp",
        acp_args=("acp",),
        sign_in=("auth", "login"),
        update_command="opencode upgrade",
        account_env="xdg",
    ),
    "kiro": AdapterSpec(
        id="kiro",
        install_page="https://kiro.dev/docs/getting-started/installation/",
        install_command="curl -fsSL https://cli.kiro.dev/install | bash",
        name="Kiro",
        program="kiro-cli",
        driver_kind="acp",
        acp_args=("acp",),
        sign_in=("login",),
        update_command="kiro-cli update",
        account_env="xdg",
    ),
    "copilot": AdapterSpec(
        id="copilot",
        install_page="https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/install-copilot-cli",
        install_command="npm install -g @github/copilot --registry=https://registry.npmjs.org/",
        name="GitHub Copilot",
        program="copilot",
        driver_kind="acp",
        acp_args=("--acp", "--stdio"),
        sign_in=("login",),
        update_command="npm update -g @github/copilot",
        account_env="xdg",
    ),
    "pi": AdapterSpec(
        id="pi", name="Pi", program="pi", driver_kind="pi", oldest=(0, 84, 3),
        install_command="npm install -g --ignore-scripts @earendil-works/pi-coding-agent --registry=https://registry.npmjs.org/",
        install_page="https://pi.dev", update_command="pi update",
    ),
    "muse": AdapterSpec(
        id="muse", name="Muse Code", program="muse", driver_kind="muse",
        install_command="curl -fsSL https://dev.meta.ai/install.sh | bash",
        install_page="https://dev.meta.ai/docs/muse-code", sign_in=("login",),
    ),
    "fx": AdapterSpec(
        id="fx",
        name="fx",
        program="fx",
        driver_kind="acp",
        acp_args=("acp",),
        oldest=(0, 0, 13),
        install_command="curl -fsSL https://fx.sh/setup.sh | bash",
        install_page="https://fx.sh",
        sign_in=("login",),
        update_command="fx upgrade",
    ),
    "grok": AdapterSpec(
        id="grok",
        install_page="https://grok.com/build",
        install_command="curl -fsSL https://grok.com/product/build/install.sh | bash",
        name="Grok Build",
        program="grok",
        driver_kind="acp",
        acp_args=("acp",),
    ),
}

# The makers' lines for PowerShell. Whoever has none here only has a page to get it from.
_FOR_WINDOWS = {
    "claude": "irm https://claude.ai/install.ps1 | iex",
    "codex": "irm https://chatgpt.com/codex/install.ps1 | iex",
    "antigravity": "irm https://antigravity.google/cli/install.ps1 | iex",
    "opencode": "npm install -g opencode-ai --registry=https://registry.npmjs.org/",
    "copilot": ADAPTERS["copilot"].install_command,
    "pi": ADAPTERS["pi"].install_command,
}
if sys.platform == "win32":
    ADAPTERS = {id: replace(spec, install_command=_FOR_WINDOWS.get(id)) for id, spec in ADAPTERS.items()}
