"""What a phone from before version 3 hears: update the app, then scan the code once.

Its one key was for everything and opens nothing any more (config.py). An app from then shows what a
Mac says only after that Mac has told who it is. So these are the two answers it gets, at home in
plain HTTP and in its old room at the relay, in the encryption from then. What it asks for reaches
nothing else in the helper. The old room ends with the first phone that is paired anew, and this
file can go once nobody has such an app any more.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .clients import ROUTE_TAILSCALE, route_of
from .config import ServerConfig, decode_key, derive_key, encode_key, name_of_old_token
from .pairing import identity
from .relay import MAX_PEERS, Room

# words: draft. The app from then shows it as it is, also when somebody scans the code with it.
WORDS = (
    "The connection to your Mac is encrypted now. Update Hypergravity on this device, "
    "then scan the code on your Mac once."
)
# The app from today says with this that it was paired then. It never sends the old key itself.
HEADER = "x-hypergravity-before"

Answer = tuple[int, dict[str, Any]]


class Before:
    def __init__(self, config: ServerConfig) -> None:
        self._config = config
        # A phone that was paired then has called from the home network. Its person is near and
        # needs a code now, so the app on this Mac can show one by itself.
        self.is_here = False

    @property
    def kept(self) -> dict[str, str] | None:
        """What is left of the pairing from then, until a phone is paired anew."""
        return self._config.before

    def answer(self, path: str) -> Answer:
        return (200, dict(identity(self._config))) if path == "/health" else (426, {"detail": WORDS})

    def at_the_door(self, head: bytes, address: str) -> Answer:
        """`head` is the first line and the headers of a request in plain HTTP."""
        first, *lines = head.decode("latin-1").split("\r\n")
        headers = {name.strip().lower(): value.strip() for name, _, value in (line.partition(":") for line in lines)}
        if self.kept is not None and route_of(address) != ROUTE_TAILSCALE:
            shown = headers.get(HEADER) or name_of_old_token(headers.get("authorization", "").removeprefix("Bearer "))
            self.is_here |= secrets.compare_digest(shown.encode(), self.kept["token"].encode())
        return self.answer(first.split(" ")[1].partition("?")[0])


class _Talk:
    """The encryption from then with one phone."""

    def __init__(self, key: bytes, room: str, theirs: str) -> None:
        ours = encode_key(secrets.token_bytes(16))
        salt = decode_key(theirs) + decode_key(ours)
        if len(salt) != 32:
            raise ValueError("Not a greeting")
        self._to_phone, self._from_phone = (
            AESGCM(derive_key(key, f"hypergravity-wormhole-{way}-v2:{room}", salt)) for way in ("m2i", "i2m")
        )
        self._room, self._names, self._sent = room, f"{theirs}:{ours}", 0
        proof = hmac.new(
            derive_key(key, f"hypergravity-wormhole-hs-v2:{room}"), f"v2:{room}:{self._names}".encode(), hashlib.sha256
        )
        self.welcome = json.dumps(
            {"v": 2, "type": "wormhole_welcome", "cn": theirs, "hn": ours, "sig": encode_key(proof.digest())}
        )

    def open(self, told: dict[str, Any]) -> dict[str, Any]:
        about = f"{self._room}:i2m:{self._names}:{told['s']}".encode()
        return dict(json.loads(self._from_phone.decrypt(decode_key(told["n"]), decode_key(told["c"]), about)))

    def seal(self, value: dict[str, Any]) -> str:
        self._sent += 1
        nonce, about = secrets.token_bytes(12), f"{self._room}:m2i:{self._names}:{self._sent}".encode()
        sealed = self._to_phone.encrypt(nonce, json.dumps(value).encode(), about)
        return json.dumps({"v": 2, "s": self._sent, "n": encode_key(nonce), "c": encode_key(sealed)})


class RoomBefore(Room):
    """The room at the relay from then, for a phone that is away from home."""

    def __init__(self, before: Before, url: str) -> None:
        kept = before.kept or {}
        self._before, self._key, self._name = before, decode_key(kept["key"]), kept["room"]
        proof = encode_key(derive_key(self._key, f"hypergravity-wormhole-auth-v1:{self._name}"))
        super().__init__(url, self._name, kept["host_secret"], proof)
        self._talks: dict[str, _Talk] = {}

    @property
    def is_over(self) -> bool:
        return self._before.kept is None

    def left(self, peer: str) -> None:
        self._talks.pop(peer, None)

    def all_left(self) -> None:
        self._talks.clear()

    def came(self, peer: str, text: str) -> None:
        try:
            told = json.loads(text)
            talk: _Talk | None
            if told.get("type") == "wormhole_hello":
                self.left(peer)
                while len(self._talks) >= MAX_PEERS:
                    del self._talks[next(iter(self._talks))]
                talk = self._talks[peer] = _Talk(self._key, self._name, told["cn"])
                self.tell(peer, talk.welcome)
            elif (talk := self._talks.get(peer)) is not None and (answer := self._answer(talk.open(told))):
                self.tell(peer, talk.seal(answer))
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError, InvalidTag):
            self.left(peer)  # Not a phone from then.

    def _answer(self, asked: dict[str, Any]) -> dict[str, Any] | None:
        if asked.get("kind") == "http_req":
            status, body = self._before.answer(str(asked["path"]).partition("?")[0])
            return {
                "kind": "http_resp",
                "req_id": asked["req_id"],
                "status": status,
                "content_type": "application/json",
                "body_b64": base64.b64encode(json.dumps(body).encode()).decode(),
            }
        if asked.get("kind") == "ws_open":
            return {"kind": "ws_closed", "channel_id": asked["channel_id"], "code": 4403, "reason": WORDS}
        return None
