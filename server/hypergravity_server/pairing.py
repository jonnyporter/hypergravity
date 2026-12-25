"""Pairing URI builder and QR code rendering (terminal + PNG)."""

from __future__ import annotations

import argparse
import io
from urllib.parse import quote, urlencode

import segno

from .config import ServerConfig, get_hostname, load_or_create_config


def build_pairing_uri(
    lan_url: str,
    tailscale_url: str | None,
    token: str,
    hostname: str,
    server_id: str = "",
) -> str:
    query_params: dict[str, str] = {
        "lan": lan_url,
        "tailscale": tailscale_url or "",
        "token": token,
        "name": hostname,
    }
    if server_id:
        query_params["server_id"] = server_id
    params = urlencode(query_params, quote_via=quote)
    return f"hypergravity://pair?{params}"


def pairing_info_from_config(
    cfg: ServerConfig,
    *,
    lan_url: str | None = None,
    tailscale_url: str | None = None,
    use_precomputed_urls: bool = False,
) -> dict[str, str | None]:
    hostname = get_hostname()
    resolved_lan = lan_url if (use_precomputed_urls and lan_url is not None) else (lan_url or cfg.lan_url())
    resolved_ts = (
        tailscale_url
        if use_precomputed_urls
        else (tailscale_url if tailscale_url is not None else cfg.tailscale_url())
    )
    uri = build_pairing_uri(
        lan_url=resolved_lan,
        tailscale_url=resolved_ts,
        token=cfg.token,
        hostname=hostname,
        server_id=cfg.server_id,
    )
    return {
        "pairing_uri": uri,
        "lan_url": resolved_lan,
        "tailscale_url": resolved_ts,
        "hostname": hostname,
        "server_id": cfg.server_id,
        "token": cfg.token,
    }


def render_terminal_qr(uri: str) -> str:
    qr = segno.make(uri)
    buf = io.StringIO()
    qr.terminal(out=buf, compact=True)
    return buf.getvalue()


def render_qr_png(uri: str, scale: int = 8) -> bytes:
    qr = segno.make(uri)
    buf = io.BytesIO()
    qr.save(buf, kind="png", scale=scale, border=2)
    return buf.getvalue()


def print_pairing_banner(
    cfg: ServerConfig | None = None,
    *,
    print_token: bool = False,
    show_qr: bool = True,
) -> None:
    resolved_cfg = cfg or load_or_create_config()
    info = pairing_info_from_config(resolved_cfg)
    uri = info["pairing_uri"]
    assert uri is not None

    print("\n=== Hypergravity Pairing ===")
    print(f"Host:       {info['hostname']}")
    print(f"Server ID:  {info['server_id']}")
    print(f"LAN URL:    {info['lan_url']}")
    if info["tailscale_url"]:
        print(f"Tailscale:  {info['tailscale_url']}")
    else:
        print("Tailscale:  (not detected)")
    if print_token:
        print(f"Auth Token: {info['token']}")
        print(f"Pair URI:   {uri}\n")
    else:
        print("Auth Token: (hidden; pass --print-token to display)\n")
    if show_qr:
        print("Scan this QR code in the Hypergravity iOS app:")
        print(render_terminal_qr(uri))


def _main() -> None:
    parser = argparse.ArgumentParser(description="Print Hypergravity pairing info and QR code.")
    parser.add_argument(
        "--print-token",
        action="store_true",
        help="Print raw authentication token and pairing URI in plaintext.",
    )
    parser.add_argument(
        "--no-qr",
        action="store_true",
        help="Skip rendering the terminal QR code.",
    )
    args = parser.parse_args()
    print_pairing_banner(print_token=args.print_token, show_qr=not args.no_qr)


if __name__ == "__main__":
    _main()
