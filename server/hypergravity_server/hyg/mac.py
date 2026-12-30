"""The way to the helper on this Mac: its settings, its address, and its answers."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import ssl
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO, Self
from urllib.parse import quote

import httpx
from websockets.asyncio.client import ClientConnection, connect

from .. import i18n, platform
from ..config import DEFAULT_PORT, get_config_path, get_db_path, read_saved_config
from ..lifecycle import lock_path_for

if TYPE_CHECKING:
    from .confirm import Review

APP_ID = "net.oovra.hypergravity.mac"
# Set by the script inside the app, so that `hyg` starts the app it belongs to.
APP_VARIABLE = "HYPERGRAVITY_APP"
# Overrides `/usr/bin/open` in tests so nothing launches a real window.
OPEN_VARIABLE = "HYPERGRAVITY_OPEN"
_START_SECONDS = 25.0
KEY_CHANGED = "Hypergravity’s key changed. Quit and reopen Hypergravity, then try again."


class HygProblem(Exception):
    """Something the person can read and act on."""

    def __init__(self, message: str, *, code: str | None = None, status: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.status = status

    def matches(self, code: str, *legacy: str) -> bool:
        if self.code:
            return self.code == code
        return str(self) in legacy or any(isinstance(old, i18n.Word) and str(self) == old.source for old in legacy)


class NeedsYes(HygProblem):
    """It is only done after a yes, and this is the question."""


def _json_file(path: Any) -> dict[str, Any]:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def trusts_nobody() -> ssl.SSLContext:
    """`hyg` only calls the helper on this Mac, without TLS. Reading all certificates first takes a second on Windows."""
    return ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


def preferred_language() -> str:
    return i18n.language(os.getenv("HYPERGRAVITY_LANG") or os.getenv("LC_ALL") or os.getenv("LANG"))


class Mac:
    """The helper, once it answers. It is always this Mac, never another one."""

    def __init__(self, address: str, token: str, *, client: httpx.AsyncClient | None = None) -> None:
        self.review: Review | None = None
        self.has_sure = False
        self.address = address
        self._headers = {"Authorization": f"Bearer {token}", "Accept-Language": i18n.CURRENT_LOCALE.get(None) or preferred_language()}
        self._http = client or httpx.AsyncClient(
            base_url=address, headers=self._headers, trust_env=False, verify=trusts_nobody()
        )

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
            raise HygProblem(i18n.t("hyg.mac.reach.1", "Hypergravity isn’t running. Open the app or run hyg open."), code="not_running")
        say("Opening Hypergravity")
        open_app(in_background=True)
        end = time.monotonic() + _START_SECONDS
        while time.monotonic() < end:
            await asyncio.sleep(0.25)
            if found := await cls._look():
                return found
        raise HygProblem(i18n.t("hyg.mac.reach", "Hypergravity opened but isn’t responding. Check its window."))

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
            settings = read_saved_config(path)
        except FileNotFoundError:
            return None  # The app has never run. It writes the file when it starts.
        except OSError as exc:
            raise HygProblem(i18n.t("hyg.mac._look", "Can’t read settings at {path}.", path=path)) from exc
        except ValueError as exc:
            raise HygProblem(i18n.t("hyg.mac._look.1", "Settings file {path} is damaged.", path=path)) from exc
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
                async with httpx.AsyncClient(trust_env=False, timeout=2, verify=trusts_nobody()) as http:
                    health = (await http.get(f"{address}/health")).json()
            except (httpx.HTTPError, httpx.InvalidURL, ValueError):
                continue
            # Another program on this port must not get the key.
            if isinstance(health, dict) and health.get("server_id") == server_id:
                return cls(address, token)
        return None

    async def call(self, method: str, path: str, *, limit: float = 30, **more: Any) -> Any:
        try:
            headers = {"Accept-Language": self._headers["Accept-Language"], **more.pop("headers", {})}
            prompt = more.pop("prompt", None)
            before_send = more.pop("before_send", None)
            request = self._http.build_request(method, path, timeout=limit, headers=headers, **more)
            if method in {"POST", "PUT", "PATCH", "DELETE"}:
                from .confirm import send

                answer = await send(self, request, prompt, before_send)
            else:
                answer = await self._http.send(request)
        except httpx.TimeoutException as exc:
            raise HygProblem(i18n.t("hyg.mac.call.1", "Hypergravity timed out."), code="timeout") from exc
        except httpx.HTTPError as exc:
            raise HygProblem(i18n.t("hyg.mac.call.2", "Hypergravity stopped responding."), code="offline") from exc
        if answer.status_code == 401:
            raise HygProblem(KEY_CHANGED)
        try:
            body = answer.json()
        except ValueError:
            body = None
        if answer.is_success:
            return body
        detail = body.get("detail") if isinstance(body, dict) else None
        # FastAPI sends a bare Not Found for a route missing from an older helper.
        code = body.get("code") if isinstance(body, dict) else None
        if answer.status_code == 404 and not code and detail == "Not Found":
            raise HygProblem(i18n.t("hyg.mac.call", "Update Hypergravity on your computer to use this command."), code="old_helper", status=404)
        has_detail = isinstance(detail, str) and bool(detail)
        words = detail if has_detail else i18n.t("hyg.mac.call.3", "Hypergravity returned error {value1}.", value1=answer.status_code)
        error = (NeedsYes if isinstance(body, dict) and body.get("question") else HygProblem)(words, code=None if has_detail else "http_error", status=answer.status_code)
        if answer.status_code == 405 and (not has_detail or detail == "Method Not Allowed"):
            error.code = "old_helper"
        if isinstance(code, str):
            error.code = code
        raise error

    async def download(self, path: str, params: dict[str, Any], output: BinaryIO) -> None:
        from . import words

        try:
            async with self._http.stream("GET", path, params=params, timeout=60) as response:
                response.raise_for_status()
                async for chunk in response.aiter_bytes():
                    output.write(chunk)
                output.flush()
        except (httpx.HTTPError, OSError) as exc:
            raise HygProblem(words.RAW_FAILED) from exc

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
            additional_headers={**self._headers, "X-Hypergravity-Sure": "1"},
            proxy=None,
            max_size=None,
            open_timeout=10,
        )

    def terminal(self, terminal_id: str) -> connect:
        """Live output and input for a terminal tab."""
        address = self.address.replace("http://", "ws://", 1)
        return connect(
            f"{address}/ws/terminal/{quote(terminal_id, safe='')}",
            additional_headers={**self._headers, "X-Hypergravity-Sure": "1"},
            proxy=None,
            max_size=None,
            open_timeout=10,
        )


Live = ClientConnection


def _app_program() -> str | None:
    """The app on Windows and Linux: the one `hyg` belongs to, or the one that is installed."""
    if app := os.environ.get(APP_VARIABLE):
        return app if os.path.isfile(app) else None
    end = ".exe" if platform.IS_WINDOWS else ""
    names = (f"Hypergravity{end}", f"hypergravity-windows{end}")  # As installed, and as built in the checkout
    # The helper is in a folder beside the app, or below it.
    places = list(Path(__file__).resolve().parents[2:5])
    if platform.IS_WINDOWS:
        installed = (("LOCALAPPDATA", ""), ("LOCALAPPDATA", "Programs"), ("PROGRAMFILES", ""))
        places += [Path(os.environ[folder], below, "Hypergravity") for folder, below in installed if os.environ.get(folder)]
    return next((str(place / name) for place in places for name in names if (place / name).is_file()), None) or shutil.which(names[0])


def _start_app(*paths: str, in_background: bool) -> None:
    """The app lets the one that runs already do it. In the background, no window comes up."""
    app = _app_program()
    if app is None:
        raise HygProblem(i18n.t("hyg.mac.open_app", "Hypergravity isn’t installed on this computer."))
    # It must not end with this terminal.
    alone: dict[str, Any] = {"start_new_session": True}
    if platform.IS_WINDOWS:
        alone = {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}  # type: ignore[attr-defined]
    nothing = subprocess.DEVNULL
    try:
        subprocess.Popen(
            [app, *(["--login"] if in_background else []), *paths],
            stdin=nothing, stdout=nothing, stderr=nothing, cwd=os.path.dirname(app) or None, **alone,
        )  # fmt: skip
    except OSError as exc:
        raise HygProblem(i18n.t("hyg.mac.open_app", "Hypergravity isn’t installed on this computer.")) from exc


def open_app(*paths: str, in_background: bool = False) -> None:
    if not platform.IS_MACOS and not os.environ.get(OPEN_VARIABLE):
        return _start_app(*paths, in_background=in_background)
    app = os.environ.get(APP_VARIABLE)
    which = ["-a", app] if app else ["-b", APP_ID]
    opener = os.environ.get(OPEN_VARIABLE) or "/usr/bin/open"
    argv = [opener, *(["-g"] if in_background else []), *which, *paths]
    try:
        done = subprocess.run(argv, capture_output=True, text=True, check=False)
    except OSError as exc:
        raise HygProblem(i18n.t("hyg.mac.open_app", "Hypergravity isn’t installed on this computer.")) from exc
    if done.returncode != 0:
        raise HygProblem(i18n.t("hyg.mac.open_app", "Hypergravity isn’t installed on this computer."))
