"""End-to-end encryption (PushBox v1) for push notification payloads.

Reuses the X25519 + HKDF-SHA256 + AES-256-GCM primitives from `noise.py` and
the keys already exchanged during pairing (`mac_key`, `phone_pub`, and the
per-device `secret`). The relay only sees an opaque base64url box.
"""

from __future__ import annotations

import base64
import hashlib
import json
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .noise import KEY, TAG, NoiseError, agree, public

PUSH_BOX_VERSION = 1
PUSH_BOX_AAD_PREFIX = b"HG3P\x01"
PUSH_BOX_INFO_PREFIX = b"HG3 push v1:"
_ZERO_NONCE = bytes(12)


def _derive_key(
    ss_e: bytes, ss_s: bytes, secret: bytes, epk: bytes, mac_pub: bytes, phone_pub: bytes
) -> bytes:
    if len(secret) != KEY:
        raise NoiseError("Device secret must be 32 bytes")
    info = PUSH_BOX_INFO_PREFIX + mac_pub + phone_pub
    return HKDF(algorithm=hashes.SHA256(), length=KEY, salt=epk, info=info).derive(
        ss_e + ss_s + secret
    )


def seal_box(
    payload: dict[str, Any] | bytes,
    *,
    mac_priv: X25519PrivateKey,
    phone_pub: bytes,
    secret: bytes,
    ephemeral: X25519PrivateKey | None = None,
) -> str:
    """Seal a JSON payload dict or raw UTF-8 bytes into a base64url PushBox v1 string."""
    if len(phone_pub) != KEY:
        raise NoiseError("Phone public key must be 32 bytes")
    if len(secret) != KEY:
        raise NoiseError("Device secret must be 32 bytes")
    ek = ephemeral or X25519PrivateKey.generate()
    epk = public(ek)
    mac_pub = public(mac_priv)
    ss_e = agree(ek, phone_pub)
    ss_s = agree(mac_priv, phone_pub)
    key = _derive_key(ss_e, ss_s, secret, epk, mac_pub, phone_pub)
    plaintext = (
        payload
        if isinstance(payload, bytes)
        else json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    )
    aad = PUSH_BOX_AAD_PREFIX + epk
    ciphertext = AESGCM(key).encrypt(_ZERO_NONCE, plaintext, aad)
    raw = bytes([PUSH_BOX_VERSION]) + epk + ciphertext
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def open_box(
    box: str,
    *,
    mac_pub: bytes,
    phone_priv: X25519PrivateKey,
    secret: bytes,
) -> bytes:
    """Open a base64url PushBox v1 string with the phone's private key."""
    if not isinstance(box, str) or not box or "=" in box:
        raise NoiseError("Invalid push box encoding")
    try:
        raw = base64.urlsafe_b64decode(box + "=" * (-len(box) % 4))
    except ValueError as exc:
        raise NoiseError("Invalid push box base64") from exc
    # Reject non-canonical trailing padding characters or ignored whitespace.
    if base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii") != box:
        raise NoiseError("Non-canonical push box encoding")
    if len(raw) < 1 + KEY + TAG or raw[0] != PUSH_BOX_VERSION:
        raise NoiseError("Invalid push box header")
    if len(mac_pub) != KEY or len(secret) != KEY:
        raise NoiseError("Invalid key length")
    epk = raw[1 : 1 + KEY]
    ciphertext = raw[1 + KEY :]
    phone_pub = public(phone_priv)
    ss_e = agree(phone_priv, epk)
    ss_s = agree(phone_priv, mac_pub)
    key = _derive_key(ss_e, ss_s, secret, epk, mac_pub, phone_pub)
    aad = PUSH_BOX_AAD_PREFIX + epk
    try:
        return AESGCM(key).decrypt(_ZERO_NONCE, ciphertext, aad)
    except InvalidTag as exc:
        raise NoiseError("Could not decrypt push box") from exc


def collapse_id(secret: bytes, scope: str) -> str:
    """Per-device 16-hex collapse ID scoped by the shared pairing secret."""
    return hashlib.sha256(secret + scope.encode("utf-8")).hexdigest()[:16]
