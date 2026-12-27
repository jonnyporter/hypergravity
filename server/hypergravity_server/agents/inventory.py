"""Read model names without allowing commands or changes."""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import uuid4

from .process import AgentProblem, AgentProcess


async def start(
    program: str, env: dict[str, str], cwd: str, muse: bool, *, actions: bool = False,
) -> AgentProcess:
    limits = [] if actions else ["--disable-shell", "--disable-write"]
    args = (
        ["serve", *limits, "--no-session-log"]
        if muse else
        ["--mode", "rpc", "--no-session", "--no-approve", "--no-extensions", "--no-tools"]
    )
    env = env.copy()
    if muse:
        env.pop("META_API_KEY", None)
    return await AgentProcess.start([program, *args], cwd=cwd, env=env)


async def pi_request(child: AgentProcess, command: str, **params: str) -> dict[str, Any]:
    key = str(uuid4())
    await child.send(dict(type=command, id=key, **params))
    while event := await child.read():
        if event.get("type") == "response" and event.get("id") == key:
            if event.get("success") is True and event.get("command") == command:
                return event.get("data") or {}
            break
    raise AgentProblem("Pi could not load the model.")  # words: draft


async def initialize(child: AgentProcess) -> None:
    await child.send(dict(jsonrpc="2.0", id="initialize", method="initialize", params={
        "clientInfo": {"name": "hypergravity", "version": "1", "title": "Hypergravity"},
        "capabilities": {"requestedCapabilities": []},
    }))
    hello = await child.read()
    if not hello or hello.get("result", {}).get("schema", {}).get("version") != 1:
        raise AgentProblem("Muse Code did not start.")  # words: draft


async def models(program: str, env: dict[str, str], cwd: str, muse: bool) -> tuple[dict[str, str], str]:
    child = await start(program, env, cwd, muse)
    found: dict[str, str] = {}
    default = "default"
    try:
        async with asyncio.timeout(15):
            if muse:
                await initialize(child)
                await child.send(dict(jsonrpc="2.0", id="models", method="model/list", params={}))
                reply = await child.read()
                result = (reply or {})["result"]
                if result["providerId"] != "meta":
                    raise ValueError
                for item in result["models"]:
                    if item["providerId"] == "meta":
                        key = item["modelId"]
                        found[key] = item["displayLabel"] or key
                        if item.get("isDefault"):
                            default = key
            else:
                active = (await pi_request(child, "get_state")).get("model") or {}
                for item in (await pi_request(child, "get_available_models"))["models"]:
                    key = item["provider"] + "/" + item["id"]
                    found[key] = item.get("name") or key
                    if (item["provider"], item["id"]) == (active.get("provider"), active.get("id")):
                        default = key
    finally:
        await child.stop()
    return found, default
