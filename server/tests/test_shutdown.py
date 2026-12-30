"""Exercise the CLI's shutdown while both clients are still listening."""

import asyncio
import json
import signal
import socket
import time
from pathlib import Path

import httpx
import websockets

from phone import DoorPhone, Keys
from support.shell import IS_WINDOWS, interruptible, needed, path_with, press_ctrl_c, python_itself


async def test_quit_with_both_clients(tmp_path: Path) -> None:
    with socket.socket(socket.AF_INET6) as listener:
        listener.bind(("::1", 0))
        port = listener.getsockname()[1]
    config = tmp_path / "config.json"
    programs = tmp_path / "programs"
    programs.mkdir()
    program, told = python_itself()
    env = {
        **needed(tmp_path), **told, "HYPERGRAVITY_CONFIG_PLAINTEXT": "1",  # Only Windows locks the settings.
        "HOME": str(tmp_path), "TMPDIR": str(tmp_path), "PATH": path_with() if IS_WINDOWS else "/usr/bin:/bin", "SHELL": "/bin/false",
        "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
        "HYPERGRAVITY_CONFIG": str(config), "HYPERGRAVITY_DB": str(tmp_path / "helper.db"),
        "HYPERGRAVITY_HOST": "0:0:0:0:0:0:0:1", "HYPERGRAVITY_KEYCHAIN": "memory",
        "HYPERGRAVITY_DISABLE_MDNS": "1", "HYPERGRAVITY_DISABLE_WORMHOLE": "1",
        "HYPERGRAVITY_LM_STUDIO_URL": "http://127.0.0.1:9", "HYPERGRAVITY_LMS_BIN": "none",
        "HYPERGRAVITY_AGENTS_IN": str(programs), "HYPERGRAVITY_ENGINE": "none",
        "HYPERGRAVITY_TRASH": str(tmp_path / "Trash"),
    }
    log = tmp_path / "helper.log"
    with log.open("wb") as output:
        process = await asyncio.create_subprocess_exec(
            program, "-B", "-m", "hypergravity_server.cli", "--port", str(port),
            "--no-lms-autostart", "--no-qr", cwd=tmp_path, env=env, stderr=output, **(interruptible() if IS_WINDOWS else {}),
        )
    try:
        async with asyncio.timeout(20), httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}", trust_env=False,
        ) as client:
            while True:
                assert process.returncode is None, log.read_text()
                try:
                    await client.get("/health")
                    break
                except httpx.ConnectError:
                    await asyncio.sleep(0.05)
            headers = {"Authorization": "Bearer " + json.loads(config.read_text())["token"]}
            invite = await client.post("/api/pairing", headers=headers)
            keys = Keys.from_code(invite.raise_for_status().json()["pairing_uri"])
            phone = await DoorPhone.connect(keys, port, host="::1")
            try:
                await phone.websocket("/ws/events")
                async with websockets.connect(
                    f"ws://127.0.0.1:{port}/ws/events", additional_headers=headers,
                ) as mac:
                    await mac.send('{"type":"ping"}')
                    assert json.loads(await mac.recv())["type"] == "pong"
                    waiting = asyncio.create_task(client.get("/api/agents/events", headers=headers))
                    await asyncio.sleep(0.15)
                    assert not waiting.done()
                    start = time.monotonic()
                    if IS_WINDOWS:  # Nothing else there asks a program to end.
                        await asyncio.to_thread(press_ctrl_c, process)
                    else:
                        process.terminate()
                    await process.wait()
                    elapsed = time.monotonic() - start
                    response = await waiting
                    assert not log.read_text(), log.read_text()
                    assert response.raise_for_status().json()["events"] == []
                    assert process.returncode in (0, -signal.SIGTERM)
                    assert elapsed < 2
                    await phone.ended.wait()
                    await mac.wait_closed()
            finally:
                await phone.leave()
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
