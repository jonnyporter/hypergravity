"""The handshake against the public vector for exactly this pattern, and what must never open."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from hypergravity_server.noise import (
    MAX_PACKET,
    NAME,
    REKEY_AFTER,
    TAG,
    Channel,
    NoiseError,
    Responder,
    public,
)
from tests.phone import Initiator

VECTOR = Path(__file__).parents[2] / "tests/Channel/Tests/ChannelTests/vector.json"


@pytest.fixture(scope="module")
def vector() -> dict[str, Any]:
    told = json.loads(VECTOR.read_text())

    def read(value: Any) -> Any:
        if isinstance(value, list):
            return [read(one) for one in value]
        return {k: bytes.fromhex(v) for k, v in value.items()} if isinstance(value, dict) else bytes.fromhex(value)

    return {
        k: (v if k in ("source", "protocol_name") else read(v)) for k, v in told.items()
    }


def _key(raw: bytes) -> X25519PrivateKey:
    return X25519PrivateKey.from_private_bytes(raw)


def _both(vector: dict[str, Any]) -> tuple[Initiator, Responder]:
    phone = Initiator(
        _key(vector["init_static"]), vector["init_remote_static"], vector["init_prologue"],
        vector["messages"][0]["payload"], ephemeral=_key(vector["init_ephemeral"]),
    )
    return phone, Responder(_key(vector["resp_static"]), vector["resp_prologue"], phone.message)


def test_the_public_vector(vector: dict[str, Any]) -> None:
    assert vector["protocol_name"].encode() == NAME and len(NAME) == 32
    messages = vector["messages"]
    phone, mac = _both(vector)
    assert phone.message == messages[0]["ciphertext"]
    assert mac.payload == messages[0]["payload"]
    assert mac.phone == public(_key(vector["init_static"]))

    answer, from_mac = mac.answer(
        vector["resp_psks"][0], messages[1]["payload"], ephemeral=_key(vector["resp_ephemeral"])
    )
    assert answer == messages[1]["ciphertext"]
    payload, from_phone = phone.finish(vector["init_psks"][0], answer)
    assert payload == messages[1]["payload"]
    assert mac._state.hash == phone._state.hash == vector["handshake_hash"]

    sender, other = from_phone, from_mac
    for message in messages[2:]:
        assert sender.seal(message["payload"]) == message["ciphertext"]
        assert other.open(message["ciphertext"]) == message["payload"]
        sender, other = other, sender


def _channels() -> tuple[Channel, Channel]:
    one, two = bytes([1]) * 32, bytes([2]) * 32
    return Channel(send=one, receive=two), Channel(send=two, receive=one)


def test_the_key_changes_as_the_specification_says() -> None:
    phone, mac = _channels()
    key = bytes([1]) * 32
    for count in range(3 * REKEY_AFTER + 2):
        if count and count % REKEY_AFTER == 0:
            key = AESGCM(key).encrypt(bytes(4) + b"\xff" * 8, bytes(32), None)[:32]
        packet = phone.seal(b"text")
        # The count goes on, so no pair of key and nonce is ever used twice.
        assert packet == AESGCM(key).encrypt(bytes(4) + count.to_bytes(8), b"text", None)
        assert mac.open(packet) == b"text"


@pytest.mark.parametrize("at", [0, 1, REKEY_AFTER - 1, REKEY_AFTER, REKEY_AFTER + 1])
@pytest.mark.parametrize("kind", ["missing", "twice", "swapped", "changed", "cut", "own", "empty"])
def test_nothing_opens_after_something_wrong(kind: str, at: int) -> None:
    phone, mac = _channels()
    packets = [phone.seal(b"%d" % n) for n in range(at + 3)]
    for packet in packets[:at]:
        mac.open(packet)
    wrong = {
        "missing": packets[at + 1],
        "twice": packets[at - 1] if at else b"\0" * 20,
        "swapped": packets[at + 2],
        "changed": bytes([packets[at][0] ^ 1]) + packets[at][1:],
        "cut": packets[at][:-1],
        "own": mac.seal(b"back to where it came from"),
        "empty": b"",
    }[kind]
    with pytest.raises(NoiseError):
        mac.open(wrong)
    # Not even the right one.
    with pytest.raises(NoiseError):
        mac.open(packets[at])


def test_a_packet_has_a_largest_size() -> None:
    phone, mac = _channels()
    assert len(packet := phone.seal(bytes(MAX_PACKET - TAG))) == MAX_PACKET
    assert len(mac.open(packet)) == MAX_PACKET - TAG
    with pytest.raises(ValueError):
        phone.seal(bytes(MAX_PACKET - TAG + 1))
    # The refused one was not counted.
    assert mac.open(phone.seal(b"next")) == b"next"


def test_every_bit_of_both_messages_counts(vector: dict[str, Any]) -> None:
    own, secret = _key(vector["resp_static"]), vector["resp_psks"][0]
    phone, mac = _both(vector)
    answer, _ = mac.answer(secret, b"mac")
    for bit in range(8 * len(phone.message)):
        wrong = bytearray(phone.message)
        wrong[bit // 8] ^= 1 << bit % 8
        try:
            changed = Responder(own, vector["resp_prologue"], bytes(wrong))
        except NoiseError:
            continue
        # The highest bit of a point is ignored by X25519, but the hash knows it.
        raise AssertionError((bit, changed.payload))
    for bit in range(8 * len(answer)):
        wrong = bytearray(answer)
        wrong[bit // 8] ^= 1 << bit % 8
        with pytest.raises(NoiseError):
            _both(vector)[0].finish(secret, bytes(wrong))


@pytest.mark.parametrize("what", ["prologue", "mac", "secret", "phone"])
def test_both_sides_must_mean_the_same(vector: dict[str, Any], what: str) -> None:
    own, prologue = _key(vector["resp_static"]), vector["resp_prologue"]
    phone, mac = _both(vector)
    if what == "prologue":
        with pytest.raises(NoiseError):
            Responder(own, prologue + b"2", phone.message)
    elif what == "mac":
        with pytest.raises(NoiseError):
            Responder(X25519PrivateKey.generate(), prologue, phone.message)
    elif what == "secret":
        answer, _ = mac.answer(bytes(32), b"")
        with pytest.raises(NoiseError):
            phone.finish(vector["init_psks"][0], answer)
    else:
        # Somebody who has the key of the Mac, but not the one of the phone.
        answer, _ = mac.answer(vector["resp_psks"][0], b"")
        thief = Initiator(X25519PrivateKey.generate(), vector["init_remote_static"], prologue, b"")
        with pytest.raises(NoiseError):
            thief.finish(vector["init_psks"][0], answer)


@pytest.mark.parametrize("point", [bytes(32), b"\1" + bytes(31)])
def test_points_that_make_every_secret_the_same(vector: dict[str, Any], point: bytes) -> None:
    with pytest.raises(NoiseError):
        Responder(_key(vector["resp_static"]), b"", point + bytes(64))
