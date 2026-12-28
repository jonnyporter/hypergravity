"""The pairing code: a link with everything a phone needs to find this Mac and to come in once."""

from __future__ import annotations

import io
import platform
from urllib.parse import quote, urlencode

import segno

from . import __version__, model_wire
from .config import ServerConfig, get_hostname
from .devices import INVITATION_SECONDS, Devices


def identity(cfg: ServerConfig) -> dict[str, str | int]:
    """Who answers here. Told to everybody on this Mac, so nothing in it is a secret."""
    return {
        "status": "ok",
        "app": "Hypergravity",
        "server_id": cfg.server_id,
        "hostname": get_hostname(),
        "version": __version__,
        "os": platform.system().lower(),
        "arch": platform.machine().lower(),
        "model_stream": model_wire.VERSION,
    }


def pairing_places(
    cfg: ServerConfig, *, lan_url: str, tailscale_url: str | None, relay_url: str | None
) -> dict[str, str | None]:
    """Where this Mac can be found. Nothing in it is a secret."""
    return {
        "lan_url": lan_url,
        "tailscale_url": tailscale_url,
        "wormhole_url": relay_url,
        "hostname": get_hostname(),
        "server_id": cfg.server_id,
    }


def new_pairing_code(
    cfg: ServerConfig, devices: Devices, places: dict[str, str | None]
) -> dict[str, str | int | None]:
    """A code for one phone. Whoever has it before that phone uses it can come in instead, so it is
    only for the screen of this Mac."""
    fields = {
        "lan": places["lan_url"],
        "tailscale": places["tailscale_url"],
        "name": places["hostname"],
        "server_id": cfg.server_id,
        "mac": devices.public_key,
        "invite": devices.invite(),
        # Opens nothing. An app from before version 3 needs one to take the code at all, and then
        # hears from this Mac that it has to be updated (before.py).
        "token": "0",
    }
    if places["wormhole_url"]:
        # That app does not know these names, so it leaves the relay out.
        fields |= {
            "relay": places["wormhole_url"],
            "place": cfg.wormhole_room_id,
            "proof": cfg.wormhole_client_proof,
        }
    link = urlencode({name: value or "" for name, value in fields.items()}, quote_via=quote)
    return {**places, "pairing_uri": f"hypergravity://pair?{link}", "seconds": INVITATION_SECONDS}


def render_terminal_qr(uri: str) -> str:
    qr = segno.make(uri)
    buf = io.StringIO()
    qr.terminal(out=buf, compact=True)
    return buf.getvalue()
