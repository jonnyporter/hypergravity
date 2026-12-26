"""Starts the Hypergravity helper, adding project text from AHEAD_TEXT to instructions."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from pathlib import Path

HERE = Path(__file__).resolve().parent
SERVER = HERE.parent / "server"
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

from hypergravity_server import agent, cli, instructions  # noqa: E402
from hypergravity_server.models import Instructions  # noqa: E402

_ORIGINAL = instructions.of_project


def install(env: Mapping[str, str] | None = None) -> bool:
    """Replaces `instructions.of_project` when `AHEAD_TEXT` is set in `env`."""
    mapping = os.environ if env is None else env
    raw = (mapping.get("AHEAD_TEXT") or "").strip()
    if not raw:
        return False
    text_path = Path(raw)
    base_fn = _ORIGINAL

    def of_project(folder: str, original: str | None = None, *, room: int) -> Instructions:
        base = base_fn(folder, original, room=room)
        try:
            extra = text_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return base
        if not extra:
            return base
        combined = f"{base.text}\n\n{extra}" if base.text else extra
        return Instructions(files=list(base.files), text=combined)

    # `agent._new_instructions` calls `instructions.of_project` through its imported module.
    instructions.of_project = of_project
    agent.instructions.of_project = of_project
    return True


def main(argv: list[str] | None = None) -> int:
    install()
    return cli.main(argv)


if __name__ == "__main__":
    sys.exit(main())
