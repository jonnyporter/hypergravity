"""Single Python CLI entry point for starting the Hypergravity daemon safely."""

from __future__ import annotations

import argparse
import asyncio
import base64
import io
import json
import os
import signal
import socket
import sys
import threading
from collections.abc import Sequence
from contextlib import redirect_stdout, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

import uvicorn
from fastapi import FastAPI

from . import platform
from .callers import Callers
from .config import (
    ServerConfig,
    get_db_path,
    load_or_create_config,
    resolve_effective_wormhole_url,
    update_saved_config,
)
from .lifecycle import (
    EXIT_ALREADY_RUNNING,
    EXIT_BAD_SETTINGS,
    EXIT_PORT_IN_USE,
    STARTED_BY_APP,
    STARTED_BY_TERMINAL,
    AlreadyRunningError,
    CommandRegistry,
    InstanceLock,
    PortInUseError,
    allow_many_connections,
    exit_after,
    open_listening_sockets,
    watch_owner,
)
from .lmstudio import start_local_server
from .localmodels.service import installed
from .main import create_app
from .pairing import new_pairing_code, pairing_places, render_terminal_qr
from .places.ssh import serve_stdio

STARTED_BY_STDIO = "stdio"


def _ensure_local_lm_studio_started(lm_studio_url: str) -> None:
    """Start LM Studio's server if it runs on this Mac, and say how that went."""
    if installed().any:
        # It is started when a model needs it.
        return
    outcome = start_local_server(lm_studio_url)
    messages = {
        "remote": f"Using remote LM Studio at {lm_studio_url}. Skipping local startup.",
        "running": f"LM Studio is already running at {lm_studio_url}.",
        "started": "Started LM Studio on this computer.",
        "missing": "LM Studio CLI (lms) not found on PATH or at ~/.lmstudio/bin/lms.",
        "failed": "Couldn’t start LM Studio automatically. Start it manually if needed.",
    }
    print(messages[outcome], flush=True)


def resolve_effective_config(
    *,
    host: str | None = None,
    port: int | None = None,
    allow_ephemeral_port: bool = False,
) -> ServerConfig:
    """Load config once and apply explicit CLI overrides consistently."""
    cfg = load_or_create_config()
    if host is not None and host.strip():
        cfg.host = host.strip()
    if port is not None:
        min_port = 0 if allow_ephemeral_port else 1
        if not (min_port <= port <= 65535):
            raise ValueError(f"Port must be between {min_port} and 65535, got {port}.")
        cfg.port = port
    return cfg


_MAX_BOOTSTRAP_BYTES = 4096


@dataclass(frozen=True)
class _BootstrapFrame:
    bearer: str | None = None
    app_secret: str | None = None
    nonce: str | None = None


def _read_bounded_stdin_line(fd: int, max_bytes: int = _MAX_BOOTSTRAP_BYTES) -> bytes:
    """Read one newline-terminated line from `fd` byte-by-byte without over-reading past `\\n`."""
    buf = bytearray()
    while len(buf) < max_bytes:
        ch = os.read(fd, 1)
        if not ch:
            break
        buf.extend(ch)
        if ch == b"\n":
            return bytes(buf)
    raise ValueError("Bootstrap frame exceeded limit or ended before newline.")


def _read_bootstrap(app_owned: bool) -> _BootstrapFrame:
    """Read bounded Windows JSON bootstrap frame or legacy macOS 45-byte app secret from stdin.

    Windows contract (`HYPERGRAVITY_BOOTSTRAP_PIPE=1` with `--app-owned`):
      `{"version":1,"bearer":"<32B b64url>","app_secret":"<32B b64>","nonce":"<16B hex>"}\\n` (<= 4 KiB)
    Legacy macOS contract (`HYPERGRAVITY_APP_PIPE=1|trial` with `--app-owned`):
      45-byte base64 line carrying the 32-byte app secret.
    """
    bootstrap_flag = os.environ.pop("HYPERGRAVITY_BOOTSTRAP_PIPE", None)
    if bootstrap_flag == "1" and app_owned:
        raw = _read_bounded_stdin_line(sys.stdin.fileno(), _MAX_BOOTSTRAP_BYTES)
        parsed = json.loads(raw.decode("utf-8"))
        if not isinstance(parsed, dict) or parsed.get("version") != 1:
            raise ValueError("Unsupported bootstrap frame version.")
        bearer = parsed.get("bearer")
        app_secret = parsed.get("app_secret")
        nonce = parsed.get("nonce")
        if not isinstance(bearer, str) or len(bearer) < 16 or not bearer.isascii():
            raise ValueError("Invalid bootstrap bearer.")
        if not isinstance(app_secret, str) or len(base64.b64decode(app_secret, validate=True)) != 32:
            raise ValueError("Invalid bootstrap app_secret.")
        if not isinstance(nonce, str) or not (1 <= len(nonce) <= 128) or not nonce.isascii():
            raise ValueError("Invalid bootstrap nonce.")
        return _BootstrapFrame(bearer=bearer, app_secret=app_secret, nonce=nonce)

    return _BootstrapFrame(app_secret=_app_secret(app_owned))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="hypergravity-server",
        description="Start Hypergravity on this computer.",
    )
    parser.add_argument(
        "--host",
        default=None,
        help="Host to listen on (overrides settings and HYPERGRAVITY_HOST).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="Port to listen on (overrides settings and HYPERGRAVITY_PORT).",
    )
    parser.add_argument(
        "--paired-lan", action="store_true",
        help="Use a private LAN address for paired devices while the desktop API stays on loopback.",
    )
    parser.add_argument(
        "--no-qr",
        action="store_true",
        help="Skip showing the pairing QR code on startup.",
    )
    parser.add_argument(
        "--no-lms-autostart",
        action="store_true",
        help="Skip starting LM Studio automatically.",
    )
    parser.add_argument(
        "--save-port",
        action="store_true",
        help="Save the port from --port to the settings file.",
    )
    parser.add_argument(
        "--app-owned",
        action="store_true",
        help="For the Mac app: hide the banner and stop when standard input closes.",
    )
    parser.add_argument(
        "--stdio",
        action="store_true",
        help="Speak length-framed JSON over stdin and stdout with no listening port.",
    )
    args = parser.parse_args(argv)

    try:
        cfg = resolve_effective_config(
            host=args.host,
            port=args.port,
            allow_ephemeral_port=bool(args.app_owned),
        )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr, flush=True)
        return EXIT_BAD_SETTINGS

    # Preserve HYPERGRAVITY_APP_PIPE trial check before popping bootstrap env flags.
    is_trial = args.app_owned and os.environ.get("HYPERGRAVITY_APP_PIPE") == "trial"
    try:
        bootstrap = _read_bootstrap(args.app_owned)
    except (OSError, ValueError) as exc:
        print(f"Error: Invalid bootstrap frame: {exc}", file=sys.stderr, flush=True)
        return EXIT_BAD_SETTINGS

    if bootstrap.bearer is not None and args.stdio:
        # Nothing else calls there, so it takes the place of the saved one. Never written to config.json.
        cfg.token = bootstrap.bearer

    db_path = get_db_path()
    lock = InstanceLock(db_path)
    try:
        lock.acquire(
            port=0 if args.stdio else cfg.port,
            server_id=cfg.server_id,
            started_by=(
                STARTED_BY_STDIO
                if args.stdio
                else (STARTED_BY_APP if args.app_owned else STARTED_BY_TERMINAL)
            ),
        )
    except AlreadyRunningError as exc:
        print(f"Error: {exc}", file=sys.stderr, flush=True)
        return EXIT_ALREADY_RUNNING

    try:
        if args.stdio:
            return _run_stdio(cfg, db_path=db_path)
        try:
            listeners = open_listening_sockets(cfg.host, cfg.port)
        except PortInUseError as exc:
            print(f"Error: {exc}", file=sys.stderr, flush=True)
            return EXIT_PORT_IN_USE
        actual_port = int(listeners[0].getsockname()[1])
        if cfg.port == 0:
            cfg.port = actual_port
            lock.update_port(actual_port)
        if args.save_port and args.port is not None and args.port != 0:
            update_saved_config({"port": args.port})
        return _serve(
            cfg,
            *listeners,
            db_path=db_path,
            args=args,
            bootstrap=bootstrap,
            trial=is_trial,
        )
    finally:
        lock.release()


def _show_pairing_code(app: FastAPI, cfg: ServerConfig) -> None:
    places = pairing_places(
        cfg,
        lan_url=cfg.lan_url(),
        tailscale_url=cfg.tailscale_url(),
        relay_url=resolve_effective_wormhole_url(cfg.wormhole_url),
    )
    code = new_pairing_code(cfg, app.state.devices, places)
    print("\n=== Hypergravity Pairing ===")
    print(f"Host:       {places['hostname']}")
    print(f"LAN URL:    {places['lan_url']}")
    print(f"Tailscale:  {places['tailscale_url'] or '(not detected)'}")
    print(f"Wormhole:   {places['wormhole_url'] or '(disabled)'}")
    # words: draft
    print("Scan this QR code in Hypergravity on your iPhone. It pairs 1 phone and expires in 10 minutes.")
    print("`hyg pair` shows a new one.")
    print(render_terminal_qr(str(code["pairing_uri"])))


def _run_stdio(cfg: ServerConfig, *, db_path: Path) -> int:
    """Serve over stdin and stdout with no listening sockets and no uvicorn."""
    orig_stdout_fd: int | None = None
    saved_stdout_fd: int | None = None
    protocol_in: BinaryIO | None = None
    protocol_out: BinaryIO | None = None
    try:
        orig_stdout_fd = sys.stdout.fileno()
        stderr_fd = sys.stderr.fileno()
    except (AttributeError, OSError, io.UnsupportedOperation):
        protocol_out = getattr(sys.stdout, "buffer", None)
    else:
        raw_fd = os.dup(orig_stdout_fd)
        try:
            saved_stdout_fd = os.dup(orig_stdout_fd)
            # Route stray prints or child output to stderr so framed stdout stays intact.
            os.dup2(stderr_fd, orig_stdout_fd)
            protocol_out = os.fdopen(raw_fd, "wb", buffering=0)
        except Exception:
            if saved_stdout_fd is not None:
                with suppress(OSError):
                    os.close(saved_stdout_fd)
            with suppress(OSError):
                os.close(raw_fd)
            raise
    try:
        stdin_fd = sys.stdin.fileno()
    except (AttributeError, OSError, io.UnsupportedOperation):
        protocol_in = None
    else:
        raw_in_fd = os.dup(stdin_fd)
        protocol_in = os.fdopen(raw_in_fd, "rb", buffering=0)
    try:
        with redirect_stdout(sys.stderr):
            return asyncio.run(
                _serve_stdio(
                    cfg,
                    db_path=db_path,
                    protocol_in=protocol_in,
                    protocol_out=protocol_out,
                )
            )
    finally:
        if protocol_in is not None:
            with suppress(OSError):
                protocol_in.close()
        if saved_stdout_fd is not None and protocol_out is not None:
            with suppress(OSError):
                protocol_out.close()
        if saved_stdout_fd is not None and orig_stdout_fd is not None:
            with suppress(OSError):
                os.dup2(saved_stdout_fd, orig_stdout_fd)
            with suppress(OSError):
                os.close(saved_stdout_fd)


async def _serve_stdio(
    cfg: ServerConfig,
    *,
    db_path: Path,
    protocol_in: BinaryIO | None,
    protocol_out: BinaryIO | None,
) -> int:
    commands = CommandRegistry.shared()
    commands.use_file_for(db_path)
    ended = commands.end_leftovers()
    if ended:
        print(
            f"Stopped {ended} {'command' if ended == 1 else 'commands'} left over from a crash.",
            file=sys.stderr,
            flush=True,
        )
    allow_many_connections()
    stop_event = threading.Event()
    loop = asyncio.get_running_loop()
    installed_sigterm = False
    try:
        loop.add_signal_handler(signal.SIGTERM, stop_event.set)
        installed_sigterm = True
    except (NotImplementedError, RuntimeError, ValueError):
        pass
    try:
        app = create_app(
            config=cfg,
            network=None,
            callers=None,
            enable_mdns=False,
            enable_wormhole=False,
        )
        app.state.started_by = STARTED_BY_STDIO
        async with app.router.lifespan_context(app):
            return await serve_stdio(
                app,
                token=cfg.token,
                reader=protocol_in,
                writer=protocol_out,
                stop_event=stop_event,
            )
    finally:
        if installed_sigterm:
            with suppress(NotImplementedError, RuntimeError, ValueError):
                loop.remove_signal_handler(signal.SIGTERM)


def _app_secret(app_owned: bool) -> str | None:
    """Read the one fixed-size line written before launch. Never pass it to children."""
    if os.environ.pop("HYPERGRAVITY_APP_PIPE", None) not in ("1", "trial") or not app_owned:
        return None
    try:
        line = os.read(sys.stdin.fileno(), 45)
        if len(line) == 45 and line.endswith(b"\n") and len(base64.b64decode(line[:-1], validate=True)) == 32:
            return line[:-1].decode("ascii")
    except (OSError, ValueError):
        pass
    return None


def _serve(
    cfg: ServerConfig,
    local: socket.socket,
    network: socket.socket | Sequence[socket.socket] | None,
    *,
    db_path: Path,
    args: argparse.Namespace,
    bootstrap: _BootstrapFrame | None = None,
    trial: bool = False,
) -> int:
    commands = CommandRegistry.shared()
    commands.use_file_for(db_path)
    ended = commands.end_leftovers()
    if ended:
        target_stream = sys.stderr if (bootstrap and bootstrap.nonce) else sys.stdout
        print(
            f"Stopped {ended} {'command' if ended == 1 else 'commands'} left over from a crash.",
            file=target_stream,
            flush=True,
        )

    allow_many_connections()
    committed = threading.Event() if trial else None
    callers = Callers.when_possible(cfg.port, started_by_app=args.app_owned)
    if platform.IS_WINDOWS and args.app_owned and callers is None:
        print(
            "Error: Mandatory Windows peer verification could not initialize; refusing app-owned startup.",
            file=sys.stderr,
            flush=True,
        )
        local.close()
        for listener in network if isinstance(network, Sequence) else (network,):
            if listener is not None:
                listener.close()
        return EXIT_BAD_SETTINGS

    app_secret = bootstrap.app_secret if bootstrap is not None else _app_secret(args.app_owned)
    app = create_app(
        config=cfg, network=network, callers=callers,
        paired_lan=getattr(args, "paired_lan", False) and args.app_owned,
        warm_routes=args.app_owned, mac_app_secret=app_secret,
        app_key=bootstrap.bearer if bootstrap is not None else None, update_committed=committed,
    )
    app.state.started_by = STARTED_BY_APP if args.app_owned else STARTED_BY_TERMINAL

    ready_nonce = bootstrap.nonce if bootstrap is not None else None
    bound_port = int(local.getsockname()[1])

    class HelperServer(uvicorn.Server):
        async def startup(self, sockets: list[socket.socket] | None = None) -> None:
            await super().startup(sockets=sockets)
            if self.started and ready_nonce is not None:
                ready_frame = json.dumps(
                    {"version": 1, "ready": True, "port": bound_port, "nonce": ready_nonce},
                    separators=(",", ":"),
                )
                print(ready_frame, flush=True)

        async def shutdown(self, sockets: list[socket.socket] | None = None) -> None:
            # Uvicorn waits for outstanding requests before it runs the lifespan cleanup.
            app.state.work.feed.close()
            await super().shutdown(sockets)

    server = HelperServer(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=bound_port,
            # Whoever calls is known by their address, so nobody may claim another one.
            proxy_headers=False,
            timeout_graceful_shutdown=3,
            # Both HTTP access logs and WebSocket info logs include the whole address.
            access_log=False,
            log_level="warning",
        )
    )

    if args.app_owned:
        # A group of its own, so the app can end everything the helper started if it crashes.
        platform.set_own_process_group()

        def _owner_gone() -> None:
            server.should_exit = True
            exit_after(8.0)

        watch_owner(_owner_gone, committed)
        if not args.no_lms_autostart:
            threading.Thread(
                target=_ensure_local_lm_studio_started,
                args=(cfg.lm_studio_url,),
                daemon=True,
            ).start()
    else:
        if not args.no_lms_autostart:
            _ensure_local_lm_studio_started(cfg.lm_studio_url)
        if not args.no_qr:
            _show_pairing_code(app, cfg)

    if ready_nonce is None:
        print(f"Starting Hypergravity on {cfg.host}:{bound_port}", flush=True)
    else:
        print(f"Starting Hypergravity on 127.0.0.1:{bound_port}", file=sys.stderr, flush=True)
    try:
        server.run(sockets=[local])
    except KeyboardInterrupt:
        # On Windows nothing but Ctrl-C ends it in a terminal, and by now everything is closed.
        if not platform.IS_WINDOWS:
            raise
    return 0 if server.started else 1


if __name__ == "__main__":
    sys.exit(main())
