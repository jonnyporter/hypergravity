"""The way to the helper on this Mac: its settings, its address, and its answers."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
from collections.abc import Callable
from typing import Any, Self
from urllib.parse import quote

import httpx
from websockets.asyncio.client import ClientConnection, connect

from ..config import DEFAULT_PORT, get_config_path, get_db_path
from ..lifecycle import lock_path_for

APP_ID = "net.oovra.hypergravity.mac"
# Set by the script inside the app, so that `hyg` starts the app it belongs to.
APP_VARIABLE = "HYPERGRAVITY_APP"
# Overrides `/usr/bin/open` in tests so nothing launches a real window.
OPEN_VARIABLE = "HYPERGRAVITY_OPEN"
_START_SECONDS = 25.0
KEY_CHANGED = "Hypergravity’s key changed. Quit and reopen Hypergravity, then try again."


class HygProblem(Exception):
    """Something the person can read and act on."""


class NeedsYes(HygProblem):
    """It is only done after a yes, and this is the question."""


def _json_file(path: Any) -> dict[str, Any]:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


class Mac:
    """The helper, once it answers. It is always this Mac, never another one."""

    def __init__(self, address: str, token: str, *, client: httpx.AsyncClient | None = None) -> None:
        self.address = address
        self._headers = {"Authorization": f"Bearer {token}"}
        self._http = client or httpx.AsyncClient(base_url=address, headers=self._headers, trust_env=False)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self._http.aclose()

    @classmethod
    async def reach(cls, *, start: bool = True, say: Callable[[str], None] = lambda _: None) -> Self:
        """Finds the helper that runs. If there is none, opens the app and waits for it."""
        if found := await cls._look():
            return found
        if not start:
            raise HygProblem("Hypergravity isn’t running. Open the app or run hyg open.")
        say("Opening Hypergravity")
        open_app(in_background=True)
        end = time.monotonic() + _START_SECONDS
        while time.monotonic() < end:
            await asyncio.sleep(0.25)
            if found := await cls._look():
                return found
        raise HygProblem("Hypergravity opened but isn’t responding. Check its window.")

    @classmethod
    async def check_before_edit(cls) -> None:
        """A running helper knows who started hyg. A cold start needs no helper."""
        if _json_file(lock_path_for(get_db_path())).get("pid"):
            async with await cls.reach(start=False) as mac:
                await mac.get("/api/settings")

    @classmethod
    async def _look(cls) -> Self | None:
        path = get_config_path()
        try:
            settings = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None  # The app has never run. It writes the file when it starts.
        except OSError as exc:
            raise HygProblem(f"Can’t read settings at {path}.") from exc
        except ValueError as exc:
            raise HygProblem(f"Settings file {path} is damaged.") from exc
        token, server_id = settings.get("token"), settings.get("server_id")
        if not (isinstance(token, str) and token and isinstance(server_id, str) and server_id):
            return None
        ports = [
            _json_file(lock_path_for(get_db_path())).get("port"),
            os.environ.get("HYPERGRAVITY_PORT"),
            settings.get("port", DEFAULT_PORT),
        ]
        for port in dict.fromkeys(str(p) for p in ports if str(p).isdecimal()):
            address = f"http://127.0.0.1:{port}"
            try:
                async with httpx.AsyncClient(trust_env=False, timeout=2) as http:
                    health = (await http.get(f"{address}/health")).json()
            except (httpx.HTTPError, httpx.InvalidURL, ValueError):
                continue
            # Another program on this port must not get the key.
            if isinstance(health, dict) and health.get("server_id") == server_id:
                return cls(address, token)
        return None

    async def call(self, method: str, path: str, *, limit: float = 30, **more: Any) -> Any:
        try:
            answer = await self._http.request(method, path, timeout=limit, **more)
        except httpx.TimeoutException as exc:
            raise HygProblem("Hypergravity timed out.") from exc
        except httpx.HTTPError as exc:
            raise HygProblem("Hypergravity stopped responding.") from exc
        if answer.status_code == 401:
            raise HygProblem(KEY_CHANGED)
        try:
            body = answer.json()
        except ValueError:
            body = None
        if answer.is_success:
            return body
        detail = body.get("detail") if isinstance(body, dict) else None
        if answer.status_code == 404 and detail == "Not Found":
            raise HygProblem("Hypergravity is older than this version of hyg. Update the app.")
        words = detail if isinstance(detail, str) and detail else f"Hypergravity returned error {answer.status_code}."
        raise (NeedsYes if isinstance(body, dict) and body.get("question") else HygProblem)(words)

    async def get(self, path: str, **more: Any) -> Any:
        return await self.call("GET", path, **more)

    async def post(self, path: str, body: dict[str, Any] | None = None, **more: Any) -> Any:
        return await self.call("POST", path, json=body or {}, **more)

    async def patch(self, path: str, body: dict[str, Any]) -> Any:
        return await self.call("PATCH", path, json=body)

    async def delete(self, path: str) -> Any:
        return await self.call("DELETE", path)

    def live(self, session_id: str) -> connect:
        """What happens in a session, as it happens."""
        address = self.address.replace("http://", "ws://", 1)
        return connect(
            f"{address}/ws/sessions/{session_id}",
            additional_headers=self._headers,
            proxy=None,
            max_size=None,
            open_timeout=10,
        )

    def terminal(self, terminal_id: str) -> connect:
        """Live output and input for a terminal tab."""
        address = self.address.replace("http://", "ws://", 1)
        return connect(
            f"{address}/ws/terminal/{quote(terminal_id, safe='')}",
            additional_headers=self._headers,
            proxy=None,
            max_size=None,
            open_timeout=10,
        )


Live = ClientConnection


def open_app(*paths: str, in_background: bool = False) -> None:
    app = os.environ.get(APP_VARIABLE)
    which = ["-a", app] if app else ["-b", APP_ID]
    opener = os.environ.get(OPEN_VARIABLE) or "/usr/bin/open"
    argv = [opener, *(["-g"] if in_background else []), *which, *paths]
    try:
        done = subprocess.run(argv, capture_output=True, text=True, check=False)
    except OSError as exc:
        raise HygProblem("Hypergravity isn’t installed on this Mac.") from exc
    if done.returncode != 0:
        raise HygProblem("Hypergravity isn’t installed on this Mac.")
