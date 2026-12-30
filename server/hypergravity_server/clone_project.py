"""Preview a Git address, then fetch into a temporary sibling until the checkout is complete."""

from __future__ import annotations

import asyncio
import os
import re
import tempfile
from collections import deque
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, Field

from . import git_run, words


class CloneRequest(BaseModel, extra="forbid"):
    operation: Literal["preview", "fetch", "stop"]
    id: UUID
    address: str = Field(default="", max_length=2048)
    parent: str = Field(default="", max_length=4096)


class ClonePlan(BaseModel):
    address: str
    path: str
    size: int | None = None


def plan(address: str, parent: str) -> ClonePlan:
    address = address.strip()
    if re.fullmatch(r"[\w.-]+/[\w.-]+", address):
        address = f"https://github.com/{address.removesuffix('.git')}.git"
    ssh = re.fullmatch(r"git@([\w.-]+):([\w./-]+)", address)
    try:
        url = urlsplit("ssh://git@" + ssh[1] + "/" + ssh[2] if ssh else address)
        if url.port == 0:
            raise ValueError
        folder = Path(parent).expanduser().resolve(strict=True)
    except (ValueError, RuntimeError, OSError) as exc:
        raise HTTPException(400, words.CLONE_ADDRESS) from exc
    parts = url.path.strip("/").split("/")
    name = parts[-1].removesuffix(".git")
    if (url.scheme not in ("https", "ssh") or not url.hostname or url.query or url.fragment
            or url.password is not None or url.username not in (None, "git")
            or not re.fullmatch(r"(?:git@)?[\w.-]+(?::[0-9]+)?", url.netloc)
            or re.search(r"[\s\\\x00-\x1f]", address) or not parent or not folder.is_dir()
            or name in ("", ".", "..") or any(not re.fullmatch(r"[\w.-]+", p) or p in (".", "..") for p in parts)):
        raise HTTPException(400, words.CLONE_ADDRESS)
    dest = folder / name
    if dest.exists() or dest.is_symlink():
        raise HTTPException(409, words.CLONE_TAKEN)
    return ClonePlan(address=address, path=str(dest))


async def size_of(address: str) -> int | None:
    match = re.fullmatch(r"(?:https://|git@|ssh://git@)github.com[/:]([\w.-]+/[\w.-]+)", address)
    if not match:
        return None
    try:
        code, out, _ = await git_run.run(
            ["gh", "api", "--hostname", "github.com", "repos/" + match[1].removesuffix(".git"), "--jq", ".size"],
            Path.home(), limit=5, env={"GH_PROMPT_DISABLED": "1"},
        )
        if not code and out.strip().isdigit():
            return int(out) * 1024
    except (OSError, git_run.GitProblem):
        pass
    return None


async def fetch(item: ClonePlan) -> ClonePlan:
    dest = Path(item.path)
    try:
        with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".fetch-") as temp:
            code, _, _ = await git_run.run(
                ["git", "-c", "core.hooksPath=/dev/null", "-c", "submodule.recurse=false",
                 "clone", "--no-recurse-submodules", "--template=", "--", item.address, "project"],
                temp, limit=1800,
                env={"GIT_ALLOW_PROTOCOL": "https:ssh", "GIT_SSH_COMMAND": "ssh -o BatchMode=yes",
                     "GIT_ASKPASS": "/usr/bin/false" if os.path.exists("/usr/bin/false") else "false", "GCM_INTERACTIVE": "never"},
            )
            if code:
                raise HTTPException(409, words.CLONE_FAILED)
            if dest.exists() or dest.is_symlink():
                raise HTTPException(409, words.CLONE_TAKEN)
            (Path(temp) / "project").rename(dest)
            return item
    except (OSError, git_run.GitProblem) as exc:
        raise HTTPException(409, words.CLONE_FAILED) from exc


class Clones:
    def __init__(self) -> None:
        self.running: dict[UUID, asyncio.Task[ClonePlan]] = {}
        # The stop request may arrive before the original POST.
        self.stopped: deque[UUID] = deque(maxlen=256)

    async def handle(self, body: CloneRequest) -> ClonePlan | None:
        if body.operation == "stop":
            self.stopped.append(body.id)
            if task := self.running.get(body.id):
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            return None
        if body.id in self.stopped:
            raise HTTPException(409, words.CLONE_STOPPED)
        item = plan(body.address, body.parent)
        if body.operation == "preview":
            item.size = await size_of(item.address)
            return item
        if body.id in self.running:
            raise HTTPException(409, words.CLONE_TAKEN)
        task = self.running[body.id] = asyncio.create_task(fetch(item))
        try:
            return await task
        except asyncio.CancelledError as exc:
            raise HTTPException(409, words.CLONE_STOPPED) from exc
        finally:
            self.running.pop(body.id, None)
