"""Vectors and ordered synthetic streams for the phone channel."""

import hashlib
import hmac
import json
import random
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from hypergravity_server.noise import Channel, Initiator, respond

PSK = bytes(range(32))
VECTOR = Path(__file__).parents[2] / "tests/Channel/Tests/ChannelTests/exchange.json"


def test_primitives() -> None:
    # FIPS 180-4, RFC 4231 case 1, RFC 5869 A.1, RFC 7748 section 6.1 and GCM case 13.
    assert hashlib.sha256(b"abc").hexdigest() == (
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    )
    assert hmac.digest(b"\x0b" * 20, b"Hi There", "sha256").hex() == (
        "b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7"
    )
    hkdf = HKDF(hashes.SHA256(), 42, bytes(range(13)), bytes(range(240, 250)))
    assert hkdf.derive(b"\x0b" * 22).hex() == (
        "3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf34007208d5b887185865"
    )
    alice = X25519PrivateKey.from_private_bytes(bytes.fromhex(
        "77076d0a7318a57d3c16c17251b26645df4c2f87ebc0992ab177fba51db92c2a"
    ))
    bob = X25519PublicKey.from_public_bytes(bytes.fromhex(
        "de9edb7d7b7dc1b4d35b61c2ece435373f8343c85b78674dadfc7e146f882b4f"
    ))
    assert alice.exchange(bob).hex() == (
        "4a5d9d5ba4ce2de1728e3bf480350f25e07e21c947d19e3376f09b3c1e161742"
    )
    assert AESGCM(bytes(32)).encrypt(bytes(12), b"", b"").hex() == (
        "530f8afbc74536b9" "a963b4f1c4cb738b"
    )


def test_shared_exchange() -> None:
    expected = json.loads(VECTOR.read_text())
    phone = Initiator(PSK, private=X25519PrivateKey.from_private_bytes(bytes(range(32, 64))))
    reply, host = respond(
        PSK, phone.hello, private=X25519PrivateKey.from_private_bytes(bytes(range(64, 96)))
    )
    assert phone.hello.hex() == expected["hello"]
    assert reply.hex() == expected["reply"]
    channel = phone.finish(reply)
    with pytest.raises(ValueError):
        phone.finish(reply)
    frame = channel.seal(b"phone")
    assert frame.hex() == expected["phone"]
    assert host.open(frame) == b"phone"
    for _ in range(1023):
        assert host.open(channel.seal(b"")) == b""
    frame = channel.seal(b"after")
    assert frame.hex() == expected["after"]
    assert host.open(frame) == b"after"
    assert host.seal(b"host").hex() == expected["host"]


def test_handshake_is_bound_to_both_keys_and_version() -> None:
    phone = Initiator(PSK)
    hello = phone.hello
    for packet in (hello[:-1], hello + b"x", b"HG2" + hello[3:], hello[:-16] + bytes(16)):
        with pytest.raises(ValueError):
            respond(PSK, packet)
    with pytest.raises(ValueError):
        respond(bytes(32), hello)
    reply, _ = respond(PSK, hello)
    with pytest.raises(ValueError):
        Initiator(PSK).finish(reply)
    with pytest.raises(ValueError):
        phone.finish(reply[:-16] + bytes(16))


def exchange() -> tuple[Channel, Channel]:
    phone = Initiator(PSK)
    reply, host = respond(PSK, phone.hello)
    return phone.finish(reply), host


def test_ordered_records() -> None:
    rng = random.Random(631)
    for _ in range(4096):
        sender, receiver = exchange()
        expected = [rng.randbytes(rng.randrange(1, 100)) for _ in range(rng.randrange(2, 12))]
        frames = [sender.seal(data) for data in expected]
        index = rng.randrange(len(frames) - 1)
        packet = frames[index]
        match rng.randrange(8):
            case 0:
                del frames[index]
            case 1:
                frames.insert(index, packet)
            case 2:
                frames[index:index + 2] = reversed(frames[index:index + 2])
            case 3:
                frames[index] = packet[:rng.randrange(len(packet))]
            case 4:
                bit = rng.randrange(len(packet))
                frames[index] = packet[:bit] + bytes([packet[bit] ^ 1]) + packet[bit + 1:]
            case 5:
                frames[index] = exchange()[0].seal(expected[index])
            case 6:
                frames[index] = receiver.seal(expected[index])
            case _:
                assert [receiver.open(frame) for frame in frames] == expected
                continue
        prefix = []
        with pytest.raises(ValueError):
            for frame in frames:
                prefix.append(receiver.open(frame))
        assert prefix == expected[:len(prefix)]
        assert receiver.closed
        with pytest.raises(ValueError):
            receiver.open(packet)


def test_record_limits() -> None:
    phone, host = exchange()
    assert host.open(phone.seal(bytes(65519))) == bytes(65519)
    with pytest.raises(ValueError):
        phone.seal(bytes(65520))
    with pytest.raises(ValueError):
        host.open(bytes(65536))
