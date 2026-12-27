"""Faults and hardware for the journey helper. Only the tests launch it this way."""

import asyncio
import errno
import os
import sys
from pathlib import Path

from hypergravity_server import cli, main
from hypergravity_server.db import Database
from hypergravity_server.lmstudio import LoadedModelInstance, ProgressCallback
from hypergravity_server.models import ModelInfo
from tests.support.scripted_model import MODEL, ScriptedModel


class Engine(ScriptedModel):
    context = 0

    async def list_models(self) -> list[ModelInfo]:
        return [ModelInfo(id=MODEL, display_name="Coder", loaded=bool(self.context))]

    async def get_loaded_models(self) -> list[str]:
        return [MODEL] if self.context else []

    async def get_loaded_instances(self) -> list[LoadedModelInstance]:
        return [LoadedModelInstance(MODEL, MODEL, self.context)] if self.context else []

    async def load_model_streaming(
        self, model_id: str, context_length: int = 32768, progress_cb: ProgressCallback | None = None,
    ) -> None:
        assert model_id == MODEL
        self.context = context_length

    async def unload_all(self) -> None:
        self.context = 0


class Volume(Database):
    async def begin_run(self, session_id: str, started_at: str) -> bool:
        if (Path.home() / "full").exists():
            raise OSError(errno.ENOSPC, "Disk full")
        return await super().begin_run(session_id, started_at)


async def seed() -> None:
    db = Database()
    await db.init()
    for i in range(200):
        folder = Path.home() / (f"project-{i % 40}" if i % 40 else "project")
        folder.mkdir(exist_ok=True)
        await db.create_session(title=f"Work {i}", workspace_path=str(folder), agent_id="codex", model_id="default")


def hosting() -> None:
    from hypergravity_server import git_run, git_work, work_requests

    home = Path.home()
    programs = home / "programs"
    gh = programs / "gh"
    gh.write_text(f"#!{sys.executable}\n" + Path(__file__).with_name("host.py").read_text())
    gh.chmod(0o755)

    async def tools() -> str:
        return f"{programs}:{os.environ['PATH']}"

    git_work.search_path = git_run.search_path = tools
    plain = git_work._plain_remote
    git_work._plain_remote = lambda url: "github.com/me/plums" if url == str(home / "origin.git") else plain(url)
    work_requests._WHILE_OPEN = work_requests._OTHERWISE = work_requests._LONGEST_SLEEP = 0.5


if __name__ == "__main__":
    scenario = sys.argv.pop(1)
    if scenario == "many":
        asyncio.run(seed())
    if scenario == "model":
        main.models_for = lambda config: Engine("Local answer")
    if scenario == "host":
        hosting()
    if scenario == "disk":
        main.Database = Volume
    sys.exit(cli.main())
