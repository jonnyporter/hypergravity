"""Only this test project on builders without a nested macOS sandbox."""

import sys
from pathlib import Path

from hypergravity_server import cli
from hypergravity_server.models import SessionSummary
from hypergravity_server.projects import ChosenCheck
from hypergravity_server.work import Checking, CheckResult
from hypergravity_server.work_checks import WorkChecker

COMMAND = "cat hello.txt && grep -qx repaired hello.txt"


async def sample(self: WorkChecker, session: SessionSummary, checking: Checking, check: ChosenCheck) -> None:
    home = Path.home().resolve()
    root = Path(session.workspace_path).resolve()
    if (check.command != COMMAND or check.folder or not home.name.startswith("walk-")
            or root.parent != home / "worktrees" or (root / "hello.txt").is_symlink()):
        raise ValueError("Unexpected check in the test project")
    # No command, folder or gate identifier from a caller.
    result = await self._engine.ask(
        "run_check", path=str(root), name=COMMAND, command=COMMAND, folder="", limit=None,
    )
    checking.ended[check.id] = CheckResult(**result)
    self._keeper.tell(session.id)


if __name__ == "__main__":
    WorkChecker._one = sample
    sys.exit(cli.main())
