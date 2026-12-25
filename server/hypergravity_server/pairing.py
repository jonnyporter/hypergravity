"""The pairing code: a link with everything a phone needs to find this Mac and to come in once."""

from __future__ import annotations

import io
from urllib.parse import quote, urlencode

import segno

from .config import ServerConfig, get_hostname
from .devices import INVITATION_SECONDS, Devices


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
    }
    if places["wormhole_url"]:
        fields |= {
            "wormhole": places["wormhole_url"],
            "room": cfg.wormhole_room_id,
            "proof": cfg.wormhole_client_proof,
        }
    link = urlencode({name: value or "" for name, value in fields.items()}, quote_via=quote)
    return {**places, "pairing_uri": f"hypergravity://pair?{link}", "seconds": INVITATION_SECONDS}


def render_terminal_qr(uri: str) -> str:
    qr = segno.make(uri)
    buf = io.StringIO()
    qr.terminal(out=buf, compact=True)
    return buf.getvalue()
