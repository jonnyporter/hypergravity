"""Single Python CLI entry point for starting the Hypergravity daemon safely."""

from __future__ import annotations

import argparse
import logging
import re
import subprocess
import sys
from typing import Any

import httpx
import uvicorn

from .config import (
    ServerConfig,
    is_local_lm_studio_url,
    load_or_create_config,
)
from .lmstudio import find_lms_binary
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
    """Auto-start LM Studio via `lms` only when targeting localhost."""
    if not is_local_lm_studio_url(lm_studio_url):
        print(f"Using remote LM Studio backend: {lm_studio_url} (skipping local lms auto-start).")
        return

    try:
        resp = httpx.get(f"{lm_studio_url}/v1/models", timeout=2.0)
        if resp.status_code == 200:
            print(f"LM Studio server is already running on {lm_studio_url}.")
            return
    except httpx.HTTPError:
        pass

    lms_bin = find_lms_binary()
    if not lms_bin:
        print("Warning: LM Studio CLI (lms) not found on PATH or ~/.lmstudio/bin/lms.")
        return

    print("Starting LM Studio local server...")
    try:
        proc = subprocess.run(
            [lms_bin, "server", "start"],
            check=False,
            timeout=20.0,
        )
        if proc.returncode != 0:
            print("Warning: could not auto-start LM Studio server; start it manually if needed.")
    except (OSError, subprocess.SubprocessError):
        print("Warning: could not auto-start LM Studio server; start it manually if needed.")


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
    args = parser.parse_args(argv)

    cfg = resolve_effective_config(host=args.host, port=args.port)

    if not args.no_lms_autostart:
        _ensure_local_lm_studio_started(cfg.lm_studio_url)

    print_pairing_banner(
        cfg,
        print_token=args.print_token,
        show_qr=not args.no_qr,
    )

    print(f"Starting Hypergravity daemon on {cfg.host}:{cfg.port}...")
    app = create_app(config=cfg)
    uvicorn.run(
        app,
        host=cfg.host,
        port=cfg.port,
        log_config=build_uvicorn_log_config(),
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
