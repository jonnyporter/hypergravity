"""Noise_NNpsk0_25519_AESGCM_SHA256. Only empty handshake payloads are allowed.

See https://noiseprotocol.org/noise.html sections 5, 9, 11 and 12.
"""

from __future__ import annotations

from hashlib import sha256

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

NAME = b"Noise_NNpsk0_25519_AESGCM_SHA256"
VERSION = b"HG3"
HEADER = len(VERSION) + 16
MAX_PACKET = 65535
REKEY_EVERY = 1024
_RESERVED = (1 << 64) - 1


def identity(psk: bytes) -> bytes:
    return sha256(psk).digest()[:16]


def _hkdf(salt: bytes, material: bytes, count: int = 2) -> list[bytes]:
    out = HKDF(hashes.SHA256(), 32 * count, salt, b"").derive(material)
    return [out[i:i + 32] for i in range(0, len(out), 32)]


class _Direction:
    def __init__(self, key: bytes) -> None:
        self.aead = AESGCM(key)
        self.counter = 0

    def nonce(self) -> bytes:
        if self.counter >= _RESERVED:
            raise ValueError("Counter exhausted")
        return self.counter.to_bytes(12)

    def advance(self) -> None:
        self.counter += 1
        if self.counter % REKEY_EVERY == 0:
            # Noise Rekey keeps the counter and reserves the last nonce.
            key = self.aead.encrypt(_RESERVED.to_bytes(12), bytes(32), b"")[:32]
            self.aead = AESGCM(key)


class Channel:
    """One ordered byte stream in each direction. Discard on any error."""

    def __init__(self, send: bytes, receive: bytes) -> None:
        self._send = _Direction(send)
        self._receive = _Direction(receive)
        self.closed = False

    def seal(self, data: bytes) -> bytes:
        if self.closed or len(data) > MAX_PACKET - 16:
            self.closed = True
            raise ValueError("Invalid output")
        side = self._send
        packet = side.aead.encrypt(side.nonce(), data, b"")
        side.advance()
        return packet

    def open(self, packet: bytes) -> bytes:
        if self.closed or not 16 <= len(packet) <= MAX_PACKET:
            self.closed = True
            raise ValueError("Invalid packet")
        side = self._receive
        try:
            data = side.aead.decrypt(side.nonce(), packet, b"")
        except InvalidTag as exc:
            self.closed = True
            raise ValueError("Invalid packet") from exc
        side.advance()
        return data


class _Handshake:
    def __init__(self, psk: bytes, header: bytes) -> None:
        if len(psk) != 32 or header != VERSION + identity(psk):
            raise ValueError("Invalid pairing")
        initial = NAME.ljust(32, b"\0") if len(NAME) <= 32 else sha256(NAME).digest()
        self.h = sha256(initial + header).digest()
        self.ck, digest, _ = _hkdf(initial, psk, 3)
        self.mix_hash(digest)

    def mix_hash(self, data: bytes) -> None:
        self.h = sha256(self.h + data).digest()

    def ephemeral(self, public: bytes) -> None:
        self.mix_hash(public)
        self.ck, self.key = _hkdf(self.ck, public)

    def agree(self, secret: X25519PrivateKey, public: bytes) -> None:
        shared = secret.exchange(X25519PublicKey.from_public_bytes(public))
        self.ck, self.key = _hkdf(self.ck, shared)

    def payload(self, tag: bytes | None = None) -> bytes:
        cipher = AESGCM(self.key)
        if tag is None:
            tag = cipher.encrypt(bytes(12), b"", self.h)
        else:
            try:
                cipher.decrypt(bytes(12), tag, self.h)
            except InvalidTag as exc:
                raise ValueError("Invalid handshake") from exc
        self.mix_hash(tag)
        return tag


def respond(
    psk: bytes, hello: bytes, *, private: X25519PrivateKey | None = None
) -> tuple[bytes, Channel]:
    if len(hello) != HEADER + 48:
        raise ValueError("Invalid handshake")
    state = _Handshake(psk, hello[:HEADER])
    remote = hello[HEADER:-16]
    state.ephemeral(remote)
    state.payload(hello[-16:])
    secret = private or X25519PrivateKey.generate()
    public = secret.public_key().public_bytes_raw()
    state.ephemeral(public)
    state.agree(secret, remote)
    reply = public + state.payload()
    receive, send = _hkdf(state.ck, b"")
    return reply, Channel(send, receive)


class Initiator:
    """Reference phone for interoperability tests and local diagnostics."""

    def __init__(self, psk: bytes, *, private: X25519PrivateKey | None = None) -> None:
        self._private = private or X25519PrivateKey.generate()
        public = self._private.public_key().public_bytes_raw()
        header = VERSION + identity(psk)
        state = _Handshake(psk, header)
        state.ephemeral(public)
        self.hello = header + public + state.payload()
        self._state: _Handshake | None = state

    def finish(self, reply: bytes) -> Channel:
        state, self._state = self._state, None
        if state is None or len(reply) != 48:
            raise ValueError("Invalid handshake")
        state.ephemeral(reply[:32])
        state.agree(self._private, reply[:32])
        state.payload(reply[32:])
        return Channel(*_hkdf(state.ck, b""))
