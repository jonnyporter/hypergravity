"""Single Python CLI entry point for starting the Hypergravity daemon safely."""

from __future__ import annotations

import argparse
import logging
import os
import re
import socket
import sys
import threading
from pathlib import Path
from typing import Any

import uvicorn

from .channel import Listener
from .config import (
    set_owner_key,
    ServerConfig,
    get_db_path,
    load_or_create_config,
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
    exit_after,
    open_listening_socket,
    watch_owner,
)
from .lmstudio import start_local_server
from .localmodels.service import installed
from .main import create_app
from .pairing import print_pairing_banner

_TOKEN_QUERY_RE = re.compile(r"([?&]token=)[^&\s\"']+", re.IGNORECASE)


def redact_sensitive_query(text: str) -> str:
    """Redact `?token=...` or `&token=...` from log lines before emission."""
    return _TOKEN_QUERY_RE.sub(r"\1[REDACTED]", text)


class _TokenRedactingFilter(logging.Filter):
    """Logging filter that strips query tokens from uvicorn access and handshake logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_sensitive_query(record.msg)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(
                    redact_sensitive_query(a) if isinstance(a, str) else a
                    for a in record.args
                )
            elif isinstance(record.args, dict):
                record.args = {
                    k: redact_sensitive_query(v) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
        return True


def _ensure_local_lm_studio_started(lm_studio_url: str) -> None:
    """Start LM Studio's server if it runs on this Mac, and say how that went."""
    if installed().any:
        # It is started when a model needs it.
        return
    outcome = start_local_server(lm_studio_url)
    messages = {
        "remote": f"Using remote LM Studio backend: {lm_studio_url} (skipping local lms auto-start).",
        "running": f"LM Studio server is already running on {lm_studio_url}.",
        "started": "Started the LM Studio local server.",
        "missing": "Warning: LM Studio CLI (lms) not found on PATH or ~/.lmstudio/bin/lms.",
        "failed": "Warning: could not auto-start LM Studio server; start it manually if needed.",
    }
    print(messages[outcome], flush=True)


def build_uvicorn_log_config() -> dict[str, Any]:
    """Return uvicorn's default log config augmented with token-query redaction."""
    log_config = uvicorn.config.LOGGING_CONFIG.copy()
    filters = dict(log_config.get("filters") or {})
    filters["redact_token"] = {"()": f"{__name__}._TokenRedactingFilter"}
    log_config["filters"] = filters

    handlers = {k: dict(v) for k, v in (log_config.get("handlers") or {}).items()}
    for handler_cfg in handlers.values():
        existing_filters = list(handler_cfg.get("filters") or [])
        if "redact_token" not in existing_filters:
            existing_filters.append("redact_token")
        handler_cfg["filters"] = existing_filters
    log_config["handlers"] = handlers
    return log_config


def resolve_effective_config(
    *,
    host: str | None = None,
    port: int | None = None,
) -> ServerConfig:
    """Load config once and apply explicit CLI overrides consistently."""
    cfg = load_or_create_config()
    if host is not None and host.strip():
        cfg.host = host.strip()
    if port is not None:
        if not (1 <= port <= 65535):
            raise ValueError(f"Port must be between 1 and 65535, got {port}")
        cfg.port = port
    return cfg


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="hypergravity-server",
        description="Start the Hypergravity Mac agent daemon.",
    )
    parser.add_argument(
        "--host",
        default=None,
        help="Bind host (overrides config and HYPERGRAVITY_HOST).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="Bind port (overrides config and HYPERGRAVITY_PORT).",
    )
    parser.add_argument(
        "--print-token",
        action="store_true",
        help="Print the persistent authentication token and pairing URI in plaintext.",
    )
    parser.add_argument(
        "--no-qr",
        action="store_true",
        help="Do not render the terminal QR code on startup.",
    )
    parser.add_argument(
        "--no-lms-autostart",
        action="store_true",
        help="Skip auto-starting local LM Studio server.",
    )
    parser.add_argument(
        "--save-port",
        action="store_true",
        help="Keep the port given with --port in the settings file.",
    )
    parser.add_argument(
        "--app-owned",
        action="store_true",
        help="Started by the Mac app: no banner, and stop when standard input closes.",
    )
    parser.add_argument("--owner-key", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    try:
        if args.owner_key:
            if not args.app_owned:
                raise ValueError("A key requires the parent app.")
            set_owner_key(sys.stdin.buffer.read(32))
        cfg = resolve_effective_config(host=args.host, port=args.port)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr, flush=True)
        return EXIT_BAD_SETTINGS

    db_path = get_db_path()
    lock = InstanceLock(db_path)
    try:
        lock.acquire(
            port=cfg.port,
            server_id=cfg.server_id,
            started_by=STARTED_BY_APP if args.app_owned else STARTED_BY_TERMINAL,
        )
    except AlreadyRunningError as exc:
        print(f"Error: {exc}", file=sys.stderr, flush=True)
        return EXIT_ALREADY_RUNNING

    try:
        try:
            listener = open_listening_socket(cfg.host, cfg.port)
        except PortInUseError as exc:
            print(f"Error: {exc}", file=sys.stderr, flush=True)
            return EXIT_PORT_IN_USE
        if args.save_port and args.port is not None:
            update_saved_config({"port": args.port})
        return _serve(cfg, listener, db_path=db_path, args=args)
    finally:
        lock.release()


def _serve(
    cfg: ServerConfig,
    listener: socket.socket,
    *,
    db_path: Path,
    args: argparse.Namespace,
) -> int:
    commands = CommandRegistry.shared()
    commands.use_file_for(db_path)
    ended = commands.end_leftovers()
    if ended:
        print(f"Ended {ended} command(s) left over from a crash.", flush=True)

    app = create_app(config=cfg)
    app.state.started_by = STARTED_BY_APP if args.app_owned else STARTED_BY_TERMINAL
    server = uvicorn.Server(
        uvicorn.Config(
            Listener(app),
            proxy_headers=False,
            ws_max_size=65535,
            ws_max_queue=8,
            ws_per_message_deflate=False,
            host=cfg.host,
            port=cfg.port,
            log_config=build_uvicorn_log_config(),
            timeout_graceful_shutdown=3,
            access_log=not args.app_owned,
        )
    )

    if args.app_owned:
        # A group of its own, so the app can end everything the helper started if it crashes.
        try:
            os.setpgid(0, 0)
        except OSError:
            pass

        def _owner_gone() -> None:
            server.should_exit = True
            exit_after(8.0)

        watch_owner(_owner_gone)
        if not args.no_lms_autostart:
            threading.Thread(
                target=_ensure_local_lm_studio_started,
                args=(cfg.lm_studio_url,),
                daemon=True,
            ).start()
    else:
        if not args.no_lms_autostart:
            _ensure_local_lm_studio_started(cfg.lm_studio_url)
        print_pairing_banner(
            cfg, print_token=args.print_token, show_qr=not args.no_qr,
            invitation=app.state.devices.invite(),
        )

    print(f"Starting Hypergravity daemon on {cfg.host}:{cfg.port}...", flush=True)
    server.run(sockets=[listener])
    return 0 if server.started else 1


if __name__ == "__main__":
    sys.exit(main())
