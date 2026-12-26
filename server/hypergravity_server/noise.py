"""Noise_IKpsk2_25519_AESGCM_SHA256: the handshake of WireGuard, with the ciphers CryptoKit has.

Written after revision 34 of https://noiseprotocol.org/noise.html, only this pattern, for both the
side that calls and the side that answers. The phone's Swift side is `shared/Networking/Noise.swift`.
Both are checked against the public vectors in `tests/Channel/Tests/ChannelTests/vector.json`.
"""

from __future__ import annotations

import hashlib
import hmac

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

NAME = b"Noise_IKpsk2_25519_AESGCM_SHA256"
KEY = 32
TAG = 16
MAX_PACKET = 65535
REKEY_AFTER = 1024


class NoiseError(ValueError):
    """What came was not made with the right key, or is not what was sent."""


def public(key: X25519PrivateKey) -> bytes:
    return key.public_key().public_bytes_raw()


def agree(own: X25519PrivateKey, other: bytes) -> bytes:
    try:
        return own.exchange(X25519PublicKey.from_public_bytes(other))
    except ValueError as exc:  # A point that leads to the same secret for every key.
        raise NoiseError("Not a usable key") from exc


def _nonce(count: int) -> bytes:
    return bytes(4) + count.to_bytes(8)


_LAST_NONCE = _nonce(2**64 - 1)


class Symmetric:
    """What both sides know so far. Every key in it seals one thing, so the nonce is always 0."""

    def __init__(self, prologue: bytes, responder: bytes) -> None:
        self.chain = self.hash = NAME  # Exactly 32 bytes, so it is taken as it is.
        self.key = b""
        self.mix_hash(prologue)
        self.mix_hash(responder)

    def mix_hash(self, data: bytes) -> None:
        self.hash = hashlib.sha256(self.hash + data).digest()

    def _expand(self, material: bytes, parts: int) -> list[bytes]:
        root, made = hmac.digest(self.chain, material, "sha256"), [b""]
        for part in range(1, parts + 1):
            made.append(hmac.digest(root, made[-1] + bytes([part]), "sha256"))
        return made[1:]

    def mix_key(self, material: bytes) -> None:
        self.chain, self.key = self._expand(material, 2)

    def mix_ephemeral(self, key: bytes) -> None:
        """The token "e" of a handshake with a shared secret."""
        self.mix_hash(key)
        self.mix_key(key)

    def mix_secret(self, secret: bytes) -> None:
        self.chain, middle, self.key = self._expand(secret, 3)
        self.mix_hash(middle)

    def encrypt(self, data: bytes) -> bytes:
        box = AESGCM(self.key).encrypt(_nonce(0), data, self.hash)
        self.mix_hash(box)
        return box

    def decrypt(self, box: bytes) -> bytes:
        try:
            data = AESGCM(self.key).decrypt(_nonce(0), box, self.hash)
        except InvalidTag as exc:
            raise NoiseError("Not made for this key") from exc
        self.mix_hash(box)
        return data

    def split(self) -> list[bytes]:
        """The key for what the phone sends, and the key for what the Mac sends."""
        return self._expand(b"", 2)


class Initiator:
    """Makes the first message and reads the answer to it."""

    def __init__(
        self,
        own: X25519PrivateKey,
        responder: bytes,
        prologue: bytes,
        payload: bytes,
        *,
        ephemeral: X25519PrivateKey | None = None,
    ) -> None:
        self._own = own
        self._ephemeral = ephemeral or X25519PrivateKey.generate()
        self._state = state = Symmetric(prologue, responder)
        state.mix_ephemeral(public(self._ephemeral))
        state.mix_key(agree(self._ephemeral, responder))
        me = state.encrypt(public(own))
        state.mix_key(agree(own, responder))
        self.message = public(self._ephemeral) + me + state.encrypt(payload)

    def finish(self, secret: bytes, answer: bytes) -> tuple[bytes, Channel]:
        if len(answer) < KEY + TAG:
            raise NoiseError("Too short")
        # Work on a copy so a rejected answer leaves the handshake state untouched.
        state = Symmetric.__new__(Symmetric)
        state.chain = self._state.chain
        state.hash = self._state.hash
        state.key = self._state.key
        theirs = answer[:KEY]
        state.mix_ephemeral(theirs)
        state.mix_key(agree(self._ephemeral, theirs))
        state.mix_key(agree(self._own, theirs))
        state.mix_secret(secret)
        payload = state.decrypt(answer[KEY:])
        ours, others = state.split()
        self._state = state
        return payload, Channel(send=ours, receive=others)


class Responder:
    """Opens the first message. Who sent it is only sure once their next packet opens as well."""

    def __init__(self, own: X25519PrivateKey, prologue: bytes, hello: bytes) -> None:
        if len(hello) < 2 * KEY + 2 * TAG:
            raise NoiseError("Too short")
        self._state = state = Symmetric(prologue, public(own))
        self._ephemeral = hello[:KEY]
        state.mix_ephemeral(self._ephemeral)
        state.mix_key(agree(own, self._ephemeral))
        self.phone = state.decrypt(hello[KEY : 2 * KEY + TAG])
        state.mix_key(agree(own, self.phone))
        self.payload = state.decrypt(hello[2 * KEY + TAG :])

    def answer(
        self, secret: bytes, payload: bytes, *, ephemeral: X25519PrivateKey | None = None
    ) -> tuple[bytes, Channel]:
        state, own = self._state, ephemeral or X25519PrivateKey.generate()
        state.mix_ephemeral(public(own))
        state.mix_key(agree(own, self._ephemeral))
        state.mix_key(agree(own, self.phone))
        state.mix_secret(secret)
        box = state.encrypt(payload)
        theirs, ours = state.split()
        return public(own) + box, Channel(send=ours, receive=theirs)


class _Direction:
    def __init__(self, key: bytes) -> None:
        self._cipher, self._count = AESGCM(key), 0

    def _next(self) -> bytes:
        if self._count and self._count % REKEY_AFTER == 0:
            # REKEY of the specification. The old key is gone then, so whoever finds the new one
            # cannot read what was sent before.
            self._cipher = AESGCM(self._cipher.encrypt(_LAST_NONCE, bytes(KEY), None)[:KEY])
        self._count += 1
        return _nonce(self._count - 1)

    def seal(self, data: bytes) -> bytes:
        nonce = self._next()
        return self._cipher.encrypt(nonce, data, None)

    def open(self, packet: bytes) -> bytes:
        nonce = self._next()
        return self._cipher.decrypt(nonce, packet, None)


class Channel:
    """The packets after the handshake. One that is missing, doubled, moved or changed does not
    open, and nothing opens after it."""

    def __init__(self, *, send: bytes, receive: bytes) -> None:
        self._send = _Direction(send)
        self._receive: _Direction | None = _Direction(receive)

    def seal(self, data: bytes) -> bytes:
        if len(data) > MAX_PACKET - TAG:
            raise ValueError("Too long for one packet")
        return self._send.seal(data)

    def open(self, packet: bytes) -> bytes:
        receive, self._receive = self._receive, None
        if receive is None:
            raise NoiseError("Nothing opens after a packet that did not")
        try:
            data = receive.open(packet)
        except (InvalidTag, ValueError) as exc:
            raise NoiseError("Not the packet that was expected") from exc
        self._receive = receive
        return data
