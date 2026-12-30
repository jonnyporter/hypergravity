"""The first four reads need neither optional routes nor a local model scan."""

import asyncio
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import httpx
import pytest

from hypergravity_server import main
from hypergravity_server.config import load_or_create_config
from hypergravity_server.places.registry import PlaceRegistry
from tests.test_server import MockLMStudioClient


def test_update_import_never_starts_the_helper(tmp_path: Path) -> None:
    program = '''
import sys
sys.path.insert(0, sys.argv[1])
events = []
def audit(event, args):
    if event in ("socket.bind", "socket.connect", "subprocess.Popen", "sqlite3.connect"):
        events.append(event)
    if event == "open" and ".hypergravity" in str(args[0]):
        events.append("settings")
sys.addaudithook(audit)
import hypergravity_server.cli
assert not events, events
'''
    # Without these nothing with a network starts on Windows.
    more = {"SYSTEMROOT": os.environ["SYSTEMROOT"], "USERPROFILE": str(tmp_path)} if sys.platform == "win32" else {}
    subprocess.run(
        [sys.executable, "-I", "-B", "-c", program, str(Path(__file__).resolve().parents[1])],
        cwd=tmp_path, check=True, env={"HOME": str(tmp_path), "TMPDIR": str(tmp_path), "PATH": "/usr/bin:/bin", **more},
    )
    assert not list(tmp_path.iterdir())


def test_launch_imports() -> None:
    subprocess.run([sys.executable, "-c", """
import sys
from hypergravity_server.cli import create_app, ServerConfig
create_app(config=ServerConfig(token="test"), warm_routes=True)
for name in ("localmodels.routes", "computer.api", "docs.api", "places.api", "agents_api"):
    assert "hypergravity_server." + name not in sys.modules, name
"""], check=True)


@pytest.mark.asyncio
async def test_first_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    scan = asyncio.Event()
    routes = threading.Event()
    verify = main.verify_route_scopes

    async def refresh(self: PlaceRegistry) -> None:
        await scan.wait()

    def check(app: main.FastAPI) -> None:
        if any(route.path == "/api/places" for route in app.routes):
            assert routes.wait(10)
        verify(app)

    schedule = PlaceRegistry._schedule_refresh

    def patient(self: PlaceRegistry, place_id: str, work: Any, *, outer_timeout: float | None = None) -> None:
        # The first scan is given up after 1.5 seconds, and on a slow computer the reads alone take that long.
        schedule(self, place_id, work, outer_timeout=outer_timeout and 60)

    monkeypatch.setattr(PlaceRegistry, "_schedule_refresh", patient)
    monkeypatch.setattr(PlaceRegistry, "_refresh_this_mac", refresh)
    monkeypatch.setattr(main, "verify_route_scopes", check)
    config = load_or_create_config()
    app = main.create_app(config=config, lmstudio=MockLMStudioClient(), warm_routes=True,
                          enable_mdns=False, enable_wormhole=False)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://mac") as client:
            try:
                assert (await client.get("/health")).status_code == 200
                headers = {"Authorization": f"Bearer {config.token}"}
                for path in ("/api/sessions", "/api/projects", "/api/pending"):
                    assert (await client.get(path)).status_code == 401
                    assert (await client.get(path, headers=headers)).status_code == 200
                waiting = asyncio.create_task(client.get("/api/places", headers=headers))
                await asyncio.sleep(0)
                assert not waiting.done()
                routes.set()
                assert (await client.get("/api/places")).status_code == 401
                assert not waiting.done()
                scan.set()
                assert (await waiting).status_code == 200
                verify(app)
            finally:
                routes.set()
                scan.set()
